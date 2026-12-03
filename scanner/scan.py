"""
Hiren Buy Shortterm - 15-min Chartink scan logger.

Runs from GitHub Actions every few minutes during market hours.
Each run scans Chartink (Nifty 500, all conditions AND-ed) and stores the
result against the 15-min candle that is currently forming. Later runs in the
same candle overwrite earlier ones, so the last run (closest to candle close) wins.

Outputs:
  data/hits.csv   - candle, symbol, name, close, pct_change, volume
  data/log.csv    - run_time, candle, status, count, message
  docs/data.json  - pre-computed streaks/timeline for the mobile app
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
HITS = os.path.join(ROOT, "data", "hits.csv")
LOG = os.path.join(ROOT, "data", "log.csv")
OUT = os.path.join(ROOT, "docs", "data.json")

IST = timezone(timedelta(hours=5, minutes=30))
OPEN_MIN, CLOSE_MIN = 9 * 60 + 15, 15 * 60 + 30
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124 Safari/537.36")


def current_candle(now):
    """Return 'yyyy-mm-dd HH:MM' of the forming 15-min candle, or None if market closed."""
    if now.weekday() >= 5 or now.strftime("%Y-%m-%d") in CONFIG.get("holidays", []):
        return None
    m = now.hour * 60 + now.minute
    if m < OPEN_MIN or m >= CLOSE_MIN:
        return None
    start = m - (m - OPEN_MIN) % 15
    return f"{now:%Y-%m-%d} {start // 60:02d}:{start % 60:02d}"


def normalize_clause(clause):
    """Chartink's display text has 'rsi ( 14 )'; its engine needs 'rsi( 14 )'."""
    return re.sub(r"([A-Za-z%])\s+\(", r"\1(", clause)


def fetch_chartink():
    s = requests.Session()
    s.headers["User-Agent"] = UA
    home = s.get("https://chartink.com/screener/", timeout=30)
    m = re.search(r'<meta\s+name="csrf-token"\s+content="([^"]+)"', home.text, re.I)
    token = m.group(1) if m else requests.utils.unquote(s.cookies.get("XSRF-TOKEN", ""))
    if not token:
        raise RuntimeError(f"No CSRF token (HTTP {home.status_code})")
    r = s.post(
        "https://chartink.com/screener/process",
        data={"scan_clause": normalize_clause(CONFIG["scan_clause"])},
        headers={"X-CSRF-TOKEN": token, "X-Requested-With": "XMLHttpRequest",
                 "Referer": "https://chartink.com/screener/"},
        timeout=30,
    )
    if r.status_code != 200:
        raise RuntimeError(f"Chartink HTTP {r.status_code}: {r.text[:200]}")
    j = r.json()
    if j.get("scan_error"):
        raise RuntimeError("Scan error: " + str(j["scan_error"]))
    return j.get("data", [])


def read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_csv(path, rows, fields):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def build_json(days=30):
    log = read_csv(LOG)
    hits = read_csv(HITS)
    ok = sorted({r["candle"] for r in log if r["status"] == "OK"})
    dates = sorted({c[:10] for c in ok})[-days:]
    keep = set(dates)
    candles = [c for c in ok if c[:10] in keep]
    idx = {c: i for i, c in enumerate(candles)}
    n = len(candles)

    stocks = {}
    for r in hits:
        c = r["candle"]
        if c not in idx:
            continue
        o = stocks.setdefault(r["symbol"], {"s": r["symbol"], "name": r["name"], "on": set(),
                                            "close": 0, "chg": 0, "lastI": -1})
        i = idx[c]
        o["on"].add(i)
        if i >= o["lastI"]:
            o["lastI"], o["close"], o["chg"] = i, float(r["close"] or 0), float(r["pct_change"] or 0)

    out = []
    for o in stocks.values():
        on = sorted(o["on"])
        runs = []
        for i in on:
            if runs and runs[-1][0] + runs[-1][1] == i:
                runs[-1][1] += 1
            else:
                runs.append([i, 1])
        cur = 0
        k = n - 1
        while k >= 0 and k in o["on"]:
            cur += 1
            k -= 1
        out.append({"s": o["s"], "name": o["name"], "total": len(on),
                    "longest": max((r[1] for r in runs), default=0), "cur": cur,
                    "active": (n - 1) in o["on"], "lastI": o["lastI"], "runs": runs,
                    "close": o["close"], "chg": o["chg"]})
    out.sort(key=lambda x: (-x["lastI"], -x["total"]))

    last = log[-1] if log else None
    data = {"scanName": CONFIG["scan_name"], "candles": candles, "stocks": out,
            "generated": datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S"),
            "lastRun": last}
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
        f"{s['s']}  {s['close']} ({s['chg']}%)  total {s['total']}" for s in hit)
    try:
        requests.post(f"https://api.telegram.org/bot{tok}/sendMessage",
                      data={"chat_id": chat, "text": text}, timeout=20)
    except Exception as e:  # alerts must never break logging
        print("Telegram failed:", e)


def main():
    force = "--force" in sys.argv
    now = datetime.now(IST)
    candle = current_candle(now)
    if candle is None:
        if not force:
            print("Market closed – nothing to do.")
            return
        rows = fetch_chartink()  # manual test outside market hours: check only, do not save
        print(f"TEST OK – {len(rows)} stocks pass all conditions now: " +
              ", ".join(r.get("nsecode", "") for r in rows))
        return

    run_time = now.strftime("%Y-%m-%d %H:%M:%S")
    log = read_csv(LOG)
    log_fields = ["run_time", "candle", "status", "count", "message"]
    hit_fields = ["candle", "symbol", "name", "close", "pct_change", "volume"]
    try:
        rows = fetch_chartink()
    except Exception as e:
        log.append({"run_time": run_time, "candle": candle, "status": "ERROR",
                    "count": 0, "message": str(e)[:300]})
        write_csv(LOG, log, log_fields)
        build_json()
        print("ERROR:", e)
        sys.exit(1)

    hits = [h for h in read_csv(HITS) if h["candle"] != candle]  # last run in a candle wins
    hits += [{"candle": candle, "symbol": r.get("nsecode", ""), "name": r.get("name", ""),
              "close": r.get("close", ""), "pct_change": r.get("per_chg", ""),
              "volume": r.get("volume", "")} for r in rows]
    write_csv(HITS, hits, hit_fields)

    log = [l for l in log if not (l["candle"] == candle and l["status"] == "OK")]
    log.append({"run_time": run_time, "candle": candle, "status": "OK",
                "count": len(rows), "message": ""})
    write_csv(LOG, log, log_fields)

    data = build_json()
    print(f"{candle}: {len(rows)} stocks -> " + ", ".join(r.get("nsecode", "") for r in rows[:20]))
    if not force:
        notify(data)


if __name__ == "__main__":
    main()
