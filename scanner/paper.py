"""
Paper trading for the Hiren Buy Shortterm scan.

Rules (evaluated once per COMPLETED 15-min candle, so no in-candle flicker):
  * ENTRY: stock passes ALL scan conditions in the completed candle and is not held
           -> buy floor(capital_per_trade / price) shares at the current price
  * EXIT : held stock is NOT in the completed candle's scan result
           -> sell all shares at the current price
Positions are carried overnight while the stock stays in the scan.
Fill price = Chartink LTP at the moment the candle is processed (~next candle open).
Charges = approximate NSE delivery (CNC) costs, editable in config.json -> paper.charges.
"""
import csv
import json
import math
import os
from collections import defaultdict
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TRADES = os.path.join(ROOT, "data", "trades.csv")
STATE = os.path.join(ROOT, "data", "paper_state.json")
OUT = os.path.join(ROOT, "docs", "paper.json")
FIELDS = ["id", "symbol", "sector", "cap", "entry_candle", "entry_time", "entry_price", "qty",
          "exit_candle", "exit_time", "exit_price", "status"]
UNIVERSE_CLAUSE = "( {57960} ( latest close > 0 ) )"


def _read():
    if not os.path.exists(TRADES):
        return []
    with open(TRADES, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _write(rows):
    with open(TRADES, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)


def _state():
    try:
        with open(STATE) as f:
            return json.load(f)
    except Exception:
        return {"last_candle": ""}


def universe_prices(ck):
    """LTP for every Nifty 500 stock (used for fills and open-position valuation)."""
    old = ck.clause
    ck.clause = UNIVERSE_CLAUSE
    try:
        rows = ck.live()
    finally:
        ck.clause = old
    return {r["nsecode"]: float(r["close"]) for r in rows if r.get("close") not in (None, "")}


def charges(buy_val, sell_val, c, intraday=False):
    """Approx NSE equity charges. Same-day exit = intraday (MIS) rates, else delivery (CNC)."""
    turnover = buy_val + sell_val
    bp = c.get("brokerage_pct", 0) / 100
    bmax = c.get("brokerage_max", 1e9)
    brokerage = min(bp * buy_val, bmax) + min(bp * sell_val, bmax)
    exch = c.get("exchange_pct", 0.00297) / 100 * turnover
    sebi = c.get("sebi_per_crore", 10) * turnover / 1e7
    if intraday:
        stt = c.get("intraday_stt_sell_pct", 0.025) / 100 * sell_val
        stamp = c.get("intraday_stamp_pct", 0.003) / 100 * buy_val
        dp = 0
    else:
        stt = c.get("stt_pct", 0.1) / 100 * turnover
        stamp = c.get("stamp_pct", 0.015) / 100 * buy_val
        dp = c.get("dp_per_sell", 15.93) if sell_val else 0
    gst = c.get("gst_pct", 18) / 100 * (brokerage + exch + sebi)
    return brokerage + stt + exch + sebi + stamp + gst + dp


def process(ck, bt, now, cfg):
    """bt = backtest list [(candle_label, [(sym, cap, sector)])]. Returns prices used."""
    pcfg = cfg.get("paper", {})
    start = pcfg.get("start", "2000-01-01 00:00")
    capital = float(pcfg.get("capital_per_trade", 50000))
    st = _state()
    now_s = now.strftime("%Y-%m-%d %H:%M")

    def done(lbl):  # candle completed?
        end = datetime.strptime(lbl, "%Y-%m-%d %H:%M") + timedelta(minutes=15)
        return end.strftime("%Y-%m-%d %H:%M") <= now_s

    todo = [(l, s) for l, s in bt if l >= start and l > st["last_candle"] and done(l)]
    prices = universe_prices(ck)
    trades = _read()
    if todo:
        for lbl, stocks in todo:
            in_scan = {s: (cap, sec) for s, cap, sec in stocks}
            held = {t["symbol"]: t for t in trades if t["status"] == "OPEN"}
            for sym, t in held.items():          # exits
                if sym not in in_scan:
                    p = prices.get(sym)
                    if p is None:
                        print("PAPER: no price for exit", sym, "- retry next candle")
                        continue
                    t.update(exit_candle=lbl, exit_time=now.strftime("%Y-%m-%d %H:%M:%S"),
                             exit_price=f"{p:.2f}", status="CLOSED")
            for sym, (cap, sec) in in_scan.items():   # entries
                if sym in held and held[sym]["status"] == "OPEN":
                    continue
                p = prices.get(sym)
                if not p:
                    print("PAPER: no price for entry", sym)
                    continue
                qty = max(1, math.floor(capital / p))
                trades.append({"id": len(trades) + 1, "symbol": sym, "sector": sec, "cap": cap,
                               "entry_candle": lbl, "entry_time": now.strftime("%Y-%m-%d %H:%M:%S"),
                               "entry_price": f"{p:.2f}", "qty": qty, "exit_candle": "",
                               "exit_time": "", "exit_price": "", "status": "OPEN"})
            st["last_candle"] = lbl
        _write(trades)
        with open(STATE, "w") as f:
            json.dump(st, f)
        print(f"PAPER: processed {len(todo)} candle(s) up to {st['last_candle']}; "
              f"open={sum(t['status'] == 'OPEN' for t in trades)} total trades={len(trades)}")
    report(trades, prices, pcfg, bt, now)


def _bucket(n):
    return "1 candle" if n <= 1 else "2–3 candles" if n <= 3 else "4–8 candles" if n <= 8 \
        else "9–25 candles (≤1 day)" if n <= 25 else "25+ candles (multi-day)"


def _tod(lbl):
    h = lbl[11:16]
    return "09:15–10:00" if h < "10:00" else "10:00–12:00" if h < "12:00" else \
        "12:00–14:00" if h < "14:00" else "14:00–15:30"


def report(trades, prices, pcfg, bt, now):
    c = pcfg.get("charges", {})
    order = {l: i for i, (l, _) in enumerate(bt)}
    closed, opened = [], []
    for t in trades:
        ep, q = float(t["entry_price"]), int(t["qty"])
        buy = ep * q
        if t["status"] == "CLOSED":
            xp = float(t["exit_price"])
            sell = xp * q
            ch = charges(buy, sell, c, intraday=t["entry_time"][:10] == t["exit_time"][:10])
            gross = sell - buy
            held = (order.get(t["exit_candle"], 0) - order.get(t["entry_candle"], 0)) \
                if t["exit_candle"] in order and t["entry_candle"] in order else None
            closed.append({**t, "qty": q, "entry_price": ep, "exit_price": xp, "invested": round(buy, 2),
                           "gross": round(gross, 2), "charges": round(ch, 2), "net": round(gross - ch, 2),
                           "pct": round(gross / buy * 100, 2), "candles": held})
        else:
            ltp = prices.get(t["symbol"], ep)
            gross = (ltp - ep) * q
            held = len(bt) - order[t["entry_candle"]] if t["entry_candle"] in order else None
            opened.append({**t, "qty": q, "entry_price": ep, "ltp": ltp, "invested": round(buy, 2),
                           "gross": round(gross, 2), "pct": round((ltp - ep) / ep * 100, 2), "candles": held})

    wins = [t for t in closed if t["net"] > 0]
    losses = [t for t in closed if t["net"] <= 0]
    gw, gl = sum(t["net"] for t in wins), -sum(t["net"] for t in losses)
    net_real = sum(t["net"] for t in closed)

    # equity curve (realized net) + drawdown
    eq, peak, mdd, curve = 0.0, 0.0, 0.0, []
    for t in sorted(closed, key=lambda x: x["exit_time"]):
        eq += t["net"]
        peak = max(peak, eq)
        mdd = max(mdd, peak - eq)
        curve.append([t["exit_time"][:16], round(eq, 2)])

    # max capital deployed at once
    ev = []
    for t in trades:
        v = float(t["entry_price"]) * int(t["qty"])
        ev.append((t["entry_time"], v))
        if t["status"] == "CLOSED":
            ev.append((t["exit_time"], -v))
    cur = maxcap = maxpos = npos = 0
    for _, v in sorted(ev, key=lambda x: (x[0], 0 if x[1] < 0 else 1)):
        cur += v
        npos += 1 if v > 0 else -1
        maxcap, maxpos = max(maxcap, cur), max(maxpos, npos)

    def group(key):
        g = defaultdict(lambda: {"trades": 0, "wins": 0, "net": 0.0, "invested": 0.0})
        for t in closed:
            k = key(t)
            g[k]["trades"] += 1
            g[k]["wins"] += t["net"] > 0
            g[k]["net"] += t["net"]
            g[k]["invested"] += t["invested"]
        return [{"key": k, "trades": v["trades"], "winRate": round(v["wins"] / v["trades"] * 100, 1),
                 "net": round(v["net"], 2), "avgPct": round(v["net"] / v["invested"] * 100, 2)}
                for k, v in sorted(g.items(), key=lambda kv: -kv[1]["net"])]

    daily = defaultdict(lambda: {"closed": 0, "net": 0.0, "wins": 0})
    for t in closed:
        d = daily[t["exit_time"][:10]]
        d["closed"] += 1
        d["net"] += t["net"]
        d["wins"] += t["net"] > 0
    entries_by_day = defaultdict(int)
    for t in trades:
        entries_by_day[t["entry_time"][:10]] += 1
    days = sorted(set(daily) | set(entries_by_day))
    cum, daily_rows = 0.0, []
    for d in days:
        cum += daily[d]["net"]
        daily_rows.append({"date": d, "entries": entries_by_day[d], "closed": daily[d]["closed"],
                           "wins": daily[d]["wins"], "net": round(daily[d]["net"], 2), "cum": round(cum, 2)})

    unreal = sum(t["gross"] for t in opened)
    n = len(closed)
    summary = {
        "start": pcfg.get("start"), "capitalPerTrade": pcfg.get("capital_per_trade", 50000),
        "totalTrades": len(trades), "closedTrades": n, "openPositions": len(opened),
        "wins": len(wins), "losses": len(losses),
        "winRate": round(len(wins) / n * 100, 1) if n else 0,
        "grossRealized": round(sum(t["gross"] for t in closed), 2),
        "charges": round(sum(t["charges"] for t in closed), 2),
        "netRealized": round(net_real, 2), "unrealized": round(unreal, 2),
        "netTotal": round(net_real + unreal, 2),
        "avgWin": round(gw / len(wins), 2) if wins else 0,
        "avgLoss": round(-gl / len(losses), 2) if losses else 0,
        "profitFactor": round(gw / gl, 2) if gl else None,
        "expectancy": round(net_real / n, 2) if n else 0,
        "avgReturnPct": round(sum(t["pct"] for t in closed) / n, 2) if n else 0,
        "bestTrade": max(closed, key=lambda t: t["net"])["symbol"] + f" {max(t['net'] for t in closed):+.0f}" if n else "-",
        "worstTrade": min(closed, key=lambda t: t["net"])["symbol"] + f" {min(t['net'] for t in closed):+.0f}" if n else "-",
        "avgHoldCandles": round(sum(t["candles"] or 0 for t in closed) / n, 1) if n else 0,
        "maxDrawdown": round(mdd, 2), "maxCapital": round(maxcap, 2), "maxPositions": maxpos,
        "returnOnMaxCapital": round(net_real / maxcap * 100, 2) if maxcap else 0,
        "updated": now.strftime("%Y-%m-%d %H:%M"),
    }
    data = {
        "summary": summary,
        "open": sorted(opened, key=lambda t: -t["gross"]),
        "closed": sorted(closed, key=lambda t: t["exit_time"], reverse=True),
        "curve": curve, "daily": daily_rows,
        "bySector": group(lambda t: t["sector"] or "-"),
        "byHold": group(lambda t: _bucket(t["candles"] or 0)),
        "byTime": group(lambda t: _tod(t["entry_candle"])),
        "byCap": group(lambda t: t["cap"] or "-"),
        "bySymbol": group(lambda t: t["symbol"]),
    }
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, separators=(",", ":"))
