"""
Hiren Buy Shortterm - Chartink 15-min scan logger.

Every run (GitHub Actions, every 5 min on weekdays):
  1. Chartink BACKTEST  -> last 160 fifteen-minute candles, stocks passing ALL
     conditions in each candle (+ sector, cap). This is exactly the data behind
     Chartink's timeline chart, including today's running candle.
     Candles inside the 160 window are refreshed every run; older candles stay
     stored, so history keeps growing beyond 160.
  2. Chartink LIVE scan -> current price / % change for stocks in the scan now.

Files:
  data/candles.txt  - every 15-min candle seen (also candles with 0 stocks)
  data/hits.csv     - candle, symbol, sector, cap
  data/prices.json  - latest close / % change / name per symbol
  data/log.csv      - run log
  docs/data.json    - pre-computed streaks + timeline for the mobile app
"""
import csv
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = json.load(open(os.path.join(ROOT, "config.json"), encoding="utf-8"))
D = os.path.join(ROOT, "data")
CANDLES = os.path.join(D, "candles.txt")
HITS = os.path.join(D, "hits.csv")
PRICES = os.path.join(D, "prices.json")
LOG = os.path.join(D, "log.csv")
OUT = os.path.join(ROOT, "docs", "data.json")

IST = timezone(timedelta(hours=5, minutes=30))
OPEN_MIN, CLOSE_MIN = 9 * 60 + 15, 15 * 60 + 30
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124 Safari/537.36")
HIT_FIELDS = ["candle", "symbol", "sector", "cap"]
LOG_FIELDS = ["run_time", "candle", "status", "count", "message"]


def normalize_clause(clause):
    """Chartink's display text has 'rsi ( 14 )'; its engine needs 'rsi( 14 )'."""
    return re.sub(r"([A-Za-z%])\s+\(", r"\1(", clause)


def market_open(now):
    if now.weekday() >= 5 or now.strftime("%Y-%m-%d") in CONFIG.get("holidays", []):
        return False
    m = now.hour * 60 + now.minute
    return OPEN_MIN <= m < CLOSE_MIN + 12   # +12: 15:15 candle is visible in 5-min-delayed data at 15:36


class Chartink:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers["User-Agent"] = UA
        home = self.s.get("https://chartink.com/screener/", timeout=30)
        m = re.search(r'<meta\s+name="csrf-token"\s+content="([^"]+)"', home.text, re.I)
        self.token = m.group(1) if m else requests.utils.unquote(self.s.cookies.get("XSRF-TOKEN", ""))
        if not self.token:
            raise RuntimeError(f"No CSRF token (HTTP {home.status_code})")
        self.clause = normalize_clause(CONFIG["scan_clause"])

    def _post(self, url):
        r = self.s.post(url, data={"scan_clause": self.clause}, timeout=90, headers={
            "X-CSRF-TOKEN": self.token, "X-Requested-With": "XMLHttpRequest",
            "Referer": "https://chartink.com/screener/"})
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
        j = r.json()
        if j.get("scan_error"):
            raise RuntimeError("Scan error: " + str(j["scan_error"]))
        return j

    def live(self):
        return self._post("https://chartink.com/screener/process").get("data", [])

    def backtest(self):
        """[(candle_label, [(symbol, cap, sector), ...]), ...] oldest first."""
        j = self._post("https://chartink.com/backtest/process")
        times = j["metaData"][0]["tradeTimes"]
        out = []
        for t, flat in zip(times, j["aggregatedStockList"]):
            label = datetime.fromtimestamp(t / 1000, IST).strftime("%Y-%m-%d %H:%M")
            out.append((label, [(flat[i], flat[i + 1], flat[i + 2]) for i in range(0, len(flat) - 2, 3)]))
        return out


def read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_csv(path, rows, fields):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def known_candles():
    if not os.path.exists(CANDLES):
        return set()
    with open(CANDLES) as f:
        return set(f.read().split("\n")) - {""}


def build_json(days=60):
    candles = sorted(known_candles())
    keep = set(sorted({c[:10] for c in candles})[-days:])
    candles = [c for c in candles if c[:10] in keep]
    idx = {c: i for i, c in enumerate(candles)}
    n = len(candles)
    prices = load_json(PRICES, {})

    stocks = {}
    for r in read_csv(HITS):
        i = idx.get(r["candle"])
        if i is None:
            continue
        o = stocks.setdefault(r["symbol"], {"on": set(), "sector": r["sector"], "cap": r["cap"]})
        o["on"].add(i)

    out = []
    for sym, o in stocks.items():
        on = sorted(o["on"])
        runs = []
        for i in on:
            if runs and runs[-1][0] + runs[-1][1] == i:
                runs[-1][1] += 1
            else:
                runs.append([i, 1])
        cur, k = 0, n - 1
        while k >= 0 and k in o["on"]:
            cur, k = cur + 1, k - 1
        p = prices.get(sym, {})
        out.append({"s": sym, "name": p.get("name", ""), "sector": o["sector"], "cap": o["cap"],
                    "total": len(on), "longest": max(r[1] for r in runs), "cur": cur,
                    "active": (n - 1) in o["on"], "lastI": on[-1], "runs": runs,
                    "close": p.get("close"), "chg": p.get("chg"), "priceTime": p.get("time")})
    out.sort(key=lambda x: (-x["lastI"], -x["total"]))

    log = read_csv(LOG)
    data = {"scanName": CONFIG["scan_name"], "candles": candles, "stocks": out,
            "generated": datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S"),
            "lastRun": log[-1] if log else None}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, separators=(",", ":"))
    return data


def notify(data):
    tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not tok or not chat or not data["candles"]:
        return
    want = int(CONFIG.get("alert_streak", 4))
    hit = [s for s in data["stocks"] if s["active"] and s["cur"] == want]
    if not hit:
        return
    text = f"📈 {CONFIG['scan_name']} – {want} candles in a row\n" + "\n".join(
        f"{s['s']}  {s['close'] or ''} ({s['chg'] if s['chg'] is not None else '-'}%)  total {s['total']}"
        for s in hit)
    try:
        requests.post(f"https://api.telegram.org/bot{tok}/sendMessage",
                      data={"chat_id": chat, "text": text}, timeout=20)
    except Exception as e:
        print("Telegram failed:", e)


def live_changes(live):
    out = {}
    for r in live:
        try:
            out[r.get("nsecode", "")] = float(r.get("per_chg"))
        except (TypeError, ValueError):
            pass
    return out


def stored_bt(n=160):
    candles = sorted(known_candles())[-n:]
    hm = {}
    for h in read_csv(HITS):
        hm.setdefault(h["candle"], []).append((h["symbol"], h["cap"], h["sector"]))
    return [(c, hm.get(c, [])) for c in candles]


def quick():
    """1-minute check: live scan only, feeds the live (screener-style) paper strategy."""
    now = datetime.now(IST)
    if not market_open(now):
        return
    import paper
    ck = Chartink()
    live = ck.live()
    paper.process(ck, stored_bt(), now, CONFIG, live_syms={r.get("nsecode", "") for r in live}, candles=False,
                  live_chg=live_changes(live))


def main():
    force = "--force" in sys.argv
    now = datetime.now(IST)
    is_open = market_open(now)
    log = read_csv(LOG)

    # Outside market hours: sync at most once every 45 min (cron runs 8:30–16:25 IST)
    if not is_open and not force:
        last_ok = next((l for l in reversed(log) if l["status"] == "OK"), None)
        if last_ok and now - datetime.strptime(last_ok["run_time"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=IST) < timedelta(minutes=45):
            print("Market closed and recently synced – nothing to do.")
            return

    run_time = now.strftime("%Y-%m-%d %H:%M:%S")
    known = known_candles()
    try:
        ck = Chartink()
        bt = ck.backtest()
        live = ck.live()
    except Exception as e:
        log.append({"run_time": run_time, "candle": max(known) if known else "", "status": "ERROR",
                    "count": 0, "message": str(e)[:300]})
        write_csv(LOG, log[-2000:], LOG_FIELDS)
        build_json()
        print("ERROR:", e)
        sys.exit(1)

    # refresh every candle inside Chartink's 160-candle window, keep older history
    labels = {lbl for lbl, _ in bt}
    hits = [h for h in read_csv(HITS) if h["candle"] not in labels]
    for lbl, stocks in bt:
        hits += [{"candle": lbl, "symbol": s, "cap": c, "sector": sec} for s, c, sec in stocks]
    hits.sort(key=lambda h: (h["candle"], h["symbol"]))
    write_csv(HITS, hits, HIT_FIELDS)
    known |= labels
    with open(CANDLES, "w") as f:
        f.write("\n".join(sorted(known)) + "\n")

    prices = load_json(PRICES, {})
    for r in live:
        prices[r.get("nsecode", "")] = {"name": r.get("name", ""), "close": r.get("close"),
                                        "chg": r.get("per_chg"), "time": run_time[:16]}
    with open(PRICES, "w", encoding="utf-8") as f:
        json.dump(prices, f, indent=0, sort_keys=True)

    last_lbl, last_stocks = bt[-1] if bt else ("", [])
    log.append({"run_time": run_time, "candle": last_lbl, "status": "OK",
                "count": len(last_stocks), "message": f"{len(bt)} candles synced"})
    write_csv(LOG, log[-2000:], LOG_FIELDS)

    data = build_json()
    try:
        import paper
        paper.process(ck, bt, now, CONFIG, live_syms={r.get('nsecode', '') for r in live} if is_open else None,
                      live_chg=live_changes(live),
                      fill_all=force and not is_open)
    except Exception as e:  # paper trading must never break the scan logger
        print("PAPER ERROR:", e)
    print(f"Synced {len(bt)} candles ({bt[0][0] if bt else '-'} -> {last_lbl}); "
          f"last candle {len(last_stocks)} stocks: " + ", ".join(s for s, _, _ in last_stocks))
    if is_open:
        notify(data)


if __name__ == "__main__":
    if "--quick" in sys.argv:
        try:
            quick()
        except Exception as e:
            print("QUICK ERROR:", e)
    else:
        main()
