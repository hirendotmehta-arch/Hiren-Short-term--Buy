"""
Paper trading for the Hiren Buy Shortterm scan.

Several strategies run side by side on the same live signals (config.json -> paper.strategies).
Rules are evaluated once per COMPLETED 15-min candle, so there is no in-candle flicker:
  * confirm     : enter after the stock passed the scan this many candles in a row
  * out_after   : exit after the stock was out of the scan this many candles in a row
  * last_entry  : (optional) no new entries on signal candles after this time
  * square_off  : (optional) exit everything when this candle completes (intraday only)
  * mode live1  : decide on every 1-minute screener check instead of candle closes
  * entry_from / entry_until : (live strategies) only open new positions between these times
  * stop_pct / trail_pct / target_pct / square_off_time : price-based exits (live strategies);
    out_after = null means the screener signal is NOT used for exits
  * min_day_chg / max_day_chg : only buy if the stock's % change today is within this range
  * one_per_day : at most one trade per stock per day
Buy = floor(capital_per_trade / price) shares.
Free Chartink data is 5 min delayed, so:
  * a candle is judged only once it is complete in the delayed data (close + 6 min)
  * orders are decided at one check and FILLED at the next check (5 min later), whose
    delayed price equals the real market price at the decision moment.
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
PDIR = os.path.join(ROOT, "data", "paper")
STATE = os.path.join(PDIR, "state.json")
SIGNALS = os.path.join(PDIR, "signals_live.csv")   # scan result exactly as seen live, per candle
OUT = os.path.join(ROOT, "docs", "paper.json")
FIELDS = ["id", "symbol", "sector", "cap", "signal_time", "entry_candle", "entry_time", "entry_price", "qty",
          "exit_candle", "exit_time", "exit_price", "status", "peak", "exit_reason"]
UNIVERSE_CLAUSE = "( {57960} ( latest close > 0 ) )"


def _tfile(sid):
    return os.path.join(PDIR, f"trades_{sid}.csv")


def _read(sid):
    path = _tfile(sid)
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _write(sid, rows):
    os.makedirs(PDIR, exist_ok=True)
    with open(_tfile(sid), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def _migrate():
    """One-time move of the original single-strategy files to strategy A."""
    old_t, old_s = os.path.join(ROOT, "data", "trades.csv"), os.path.join(ROOT, "data", "paper_state.json")
    os.makedirs(PDIR, exist_ok=True)
    if os.path.exists(old_t) and not os.path.exists(_tfile("A")):
        os.replace(old_t, _tfile("A"))
    if os.path.exists(old_s) and not os.path.exists(STATE):
        os.replace(old_s, STATE)


def _state():
    try:
        with open(STATE) as f:
            return json.load(f)
    except Exception:
        return {"last_candle": ""}


def _live_signals():
    if not os.path.exists(SIGNALS):
        return {}
    with open(SIGNALS, newline="", encoding="utf-8") as f:
        return {r["candle"]: set(filter(None, r["symbols"].split(" "))) for r in csv.DictReader(f)}


def _save_signal(lbl, syms, processed_at):
    new = not os.path.exists(SIGNALS)
    with open(SIGNALS, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["candle", "processed_at", "count", "symbols"])
        w.writerow([lbl, processed_at, len(syms), " ".join(sorted(syms))])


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


def process(ck, bt, now, cfg, live_syms=None, candles=True, fill_all=False, live_chg=None):
    """bt = backtest list [(candle_label, [(sym, cap, sector)])] oldest first.
    candles=False: quick 1-min check (no candle-strategy decisions).
    fill_all=True: end-of-day, fill every pending order at the current (closing) price."""
    _migrate()
    pcfg = cfg.get("paper", {})
    strategies = pcfg.get("strategies") or [{"id": "A", "name": "Current", "confirm": 1, "out_after": 1}]
    capital = float(pcfg.get("capital_per_trade", 50000))
    st = _state()
    now_s = now.strftime("%Y-%m-%d %H:%M")
    now_full = now.strftime("%Y-%m-%d %H:%M:%S")

    delay = int(pcfg.get("data_delay_min", 5)) + 1   # free Chartink data is 5 min behind

    def done(lbl):  # candle complete AND visible in delayed data
        end = datetime.strptime(lbl, "%Y-%m-%d %H:%M") + timedelta(minutes=15 + delay)
        return end.strftime("%Y-%m-%d %H:%M") <= now_s

    start_all = min(x.get("start", pcfg.get("start", "2000")) for x in strategies)
    todo = [(l, s_) for l, s_ in bt if l >= start_all and l > st["last_candle"] and done(l)] if candles else []
    prices = universe_prices(ck)
    live = _live_signals()
    order = [l for l, _ in bt]
    info = {}
    for l, stocks in bt:
        for sym, cap, sec in stocks:
            info[sym] = (cap, sec)

    btmap = {l: {x[0] for x in stocks} for l, stocks in bt}

    def members(lbl):  # live snapshot if we recorded one, else Chartink backtest
        return live[lbl] if lbl in live else btmap.get(lbl, set())

    def run_len(sym, i, inside):
        n = 0
        while i >= 0 and ((sym in members(order[i])) == inside):
            n, i = n + 1, i - 1
        return n

    books = {x["id"]: _read(x["id"]) for x in strategies}

    # ---- fill orders decided earlier -------------------------------------------------
    # Chartink (free) prices are 5 min old, so the price seen 5 min AFTER a decision is
    # the real market price at the decision moment. That is the fill.
    fill_delay = timedelta(minutes=int(pcfg.get("data_delay_min", 5)), seconds=-20)

    def due(t):
        if fill_all or not t.get("signal_time"):
            return True
        return now.replace(tzinfo=None) >= datetime.strptime(t["signal_time"], "%Y-%m-%d %H:%M:%S") + fill_delay

    filled = 0
    for sid, trades in books.items():
        for t in trades:
            if t["status"].startswith("PENDING") and not due(t):
                continue
            if t["status"] == "PENDING_BUY":
                p = prices.get(t["symbol"])
                if p:
                    t.update(entry_price=f"{p:.2f}", qty=max(1, math.floor(capital / p)),
                             entry_time=now_full, status="OPEN")
                    filled += 1
            elif t["status"] == "PENDING_SELL":
                p = prices.get(t["symbol"])
                if p:
                    t.update(exit_price=f"{p:.2f}", exit_time=now_full, status="CLOSED")
                    filled += 1
    ACTIVE = ("OPEN", "PENDING_BUY", "PENDING_SELL")
    candle_strats = [x for x in strategies if not x.get("mode", "").startswith("live")]
    live5 = [x for x in strategies if x.get("mode", "").startswith("live")]   # act on every live check
    for lbl, stocks in todo:
        in_scan = {sym for sym, _, _ in stocks}
        _save_signal(lbl, in_scan, now_full)
        live[lbl] = in_scan
        i = order.index(lbl)
        for strat in candle_strats:
            if lbl < strat.get("start", pcfg.get("start", "2000")):
                continue
            trades = books[strat["id"]]
            held = {t["symbol"]: t for t in trades if t["status"] in ACTIVE}
            sq = strat.get("square_off")
            square = bool(sq) and lbl[11:] >= sq
            for sym, t in held.items():                       # exits -> pending sell
                if t["status"] == "OPEN" and (square or run_len(sym, i, False) >= int(strat.get("out_after", 1))):
                    t.update(exit_candle=lbl, signal_time=now_full, status="PENDING_SELL")
            if square or (strat.get("last_entry") and lbl[11:] > strat["last_entry"]):
                continue
            for sym in in_scan:                               # entries -> pending buy
                if sym in held:
                    continue
                if run_len(sym, i, True) < int(strat.get("confirm", 1)):
                    continue
                cap, sec = info.get(sym, ("", ""))
                trades.append({"id": len(trades) + 1, "symbol": sym, "sector": sec, "cap": cap,
                               "signal_time": now_full, "entry_candle": lbl, "entry_time": "", "entry_price": "", "qty": "",
                               "exit_candle": "", "exit_time": "", "exit_price": "", "status": "PENDING_BUY"})
        st["last_candle"] = lbl
    # ---- 5-minute strategies: act on every live scan check (forming candle) ----
    if live_syms is not None and live5:
        cnt = st.setdefault("live5", {"in": {}, "out": {}})
        held_any = {t["symbol"] for x in live5 for t in books[x["id"]] if t["status"] in ACTIVE}
        for sym in set(cnt["in"]) | set(cnt["out"]) | live_syms | held_any:
            if sym in live_syms:
                cnt["in"][sym] = cnt["in"].get(sym, 0) + 1
                cnt["out"].pop(sym, None)
            else:
                cnt["out"][sym] = cnt["out"].get(sym, 0) + 1
                cnt["in"].pop(sym, None)
        cnt["out"] = {k: v for k, v in cnt["out"].items() if k in held_any and v < 50}
        m = now.hour * 60 + now.minute
        cm = min(m - (m - 555) % 15, 15 * 60 + 15)
        lbl_now = f"{now:%Y-%m-%d} {cm // 60:02d}:{cm % 60:02d}"
        for strat in live5:
            if now_s < strat.get("start", "2000"):
                continue
            trades = books[strat["id"]]
            held = {t["symbol"]: t for t in trades if t["status"] in ACTIVE}
            hm = now.strftime("%H:%M")
            for sym, t in held.items():                     # exits -> pending sell
                if t["status"] != "OPEN":
                    continue
                why = None
                oa = strat.get("out_after")
                if oa and cnt["out"].get(sym, 0) >= int(oa):
                    why = "signal"
                p = prices.get(sym)
                if p and t.get("entry_price"):
                    e = float(t["entry_price"])
                    pk = max(float(t.get("peak") or e), p)
                    t["peak"] = f"{pk:.2f}"
                    r = p / e - 1
                    if strat.get("stop_pct") and r <= -strat["stop_pct"] / 100:
                        why = "stop-loss"
                    elif strat.get("trail_pct") and pk > e and p <= pk * (1 - strat["trail_pct"] / 100):
                        why = "trailing stop"
                    elif strat.get("target_pct") and r >= strat["target_pct"] / 100:
                        why = "target"
                if not why and strat.get("square_off_time") and hm >= strat["square_off_time"]:
                    why = "square-off"
                if why:
                    t.update(exit_candle=lbl_now, signal_time=now_full, status="PENDING_SELL", exit_reason=why)
            if m >= 15 * 60 + 30 or hm < strat.get("entry_from", "09:15") or hm > strat.get("entry_until", "15:30"):
                continue
            for sym in live_syms:
                if sym in held:
                    continue
                if cnt["in"].get(sym, 0) < int(strat.get("confirm", 1)):
                    continue
                if strat.get("one_per_day") and any(x["symbol"] == sym and x["entry_candle"][:10] == now_s[:10] for x in trades):
                    continue
                chg = (live_chg or {}).get(sym)
                if strat.get("max_day_chg") is not None and chg is not None and chg > strat["max_day_chg"]:
                    continue
                if strat.get("min_day_chg") is not None and (chg is None or chg < strat["min_day_chg"]):
                    continue
                cap, sec = info.get(sym, ("", ""))
                trades.append({"id": len(trades) + 1, "symbol": sym, "sector": sec, "cap": cap,
                               "signal_time": now_full, "entry_candle": lbl_now, "entry_time": "", "entry_price": "", "qty": "",
                               "exit_candle": "", "exit_time": "", "exit_price": "", "status": "PENDING_BUY"})
        print("PAPER live: " + ", ".join(
            f"{x['id']} open={sum(t['status'] == 'OPEN' for t in books[x['id']])}" for x in live5))

    if todo or filled or (live_syms is not None and live5):
        for strat in strategies:
            _write(strat["id"], books[strat["id"]])
        with open(STATE, "w") as f:
            json.dump(st, f)
        print(f"PAPER: processed {len(todo)} candle(s) up to {st['last_candle']}: " +
              ", ".join(f"{x['id']} open={sum(t['status'] == 'OPEN' for t in books[x['id']])}" for x in strategies))
    write_reports(strategies, books, prices, pcfg, bt, now)


def write_reports(strategies, books, prices, pcfg, bt, now):
    out = {"updated": now.strftime("%Y-%m-%d %H:%M"), "strategies": []}
    for strat in strategies:
        cfg = dict(pcfg, start=strat.get("start", pcfg.get("start")))
        r = report(books[strat["id"]], prices, cfg, bt, now)
        r.update(id=strat["id"], name=strat.get("name", strat["id"]), rules={
            k: strat.get(k) for k in ("confirm", "out_after", "last_entry", "square_off")})
        out["strategies"].append(r)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, separators=(",", ":"))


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
    trades = [t for t in trades if t["status"] != "PENDING_BUY"]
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
        "byExit": group(lambda t: t.get("exit_reason") or "signal"),
    }
    return data
