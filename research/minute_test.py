"""
Test 'Strategy N' on one day using minute-level screener membership rebuilt from strategy S's
trade log (S buys when a stock appears and sells when it disappears, checked every minute).
Prices: Yahoo Finance 1-minute bars (real-time market prices).

N rules: entries only 10:30-15:00, buy after 5 consecutive 1-min checks in the screener,
sell after 5 consecutive checks out. Fill = market price at the decision minute.
"""
import csv, json, os, sys
from datetime import datetime, timedelta
import yfinance as yf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DAY = sys.argv[1] if len(sys.argv) > 1 else "2026-12-04"
CAP = 50000
F = "%Y-%m-%d %H:%M:%S"
rows = [r for r in csv.DictReader(open(os.path.join(ROOT, "data/paper/trades_S.csv"))) if r["entry_time"][:10] == DAY]
t0 = datetime.strptime(DAY + " 09:15", "%Y-%m-%d %H:%M")
mins = [t0 + timedelta(minutes=i) for i in range(376)]          # 09:15 .. 15:30
idx = {m.strftime("%H:%M"): i for i, m in enumerate(mins)}
mem = {}
for r in rows:
    a = datetime.strptime(r["entry_time"], F) - timedelta(minutes=5)          # appeared (decision) time
    b = datetime.strptime(r["signal_time"], F) if r["status"] == "CLOSED" else mins[-1]   # removed time
    arr = mem.setdefault(r["symbol"], [False] * len(mins))
    for i, m in enumerate(mins):
        if a <= m + timedelta(seconds=30) < b:
            arr[i] = True
syms = sorted(mem)
print("symbols", len(syms), "S trades", len(rows))

df = yf.download([s + ".NS" for s in syms], start=DAY, end=(t0 + timedelta(days=1)).strftime("%Y-%m-%d"),
                 interval="1m", group_by="ticker", progress=False, threads=True, auto_adjust=False)
px = {}
for s in syms:
    try:
        d = df[s + ".NS"].dropna(subset=["Close"])
    except KeyError:
        continue
    ix = d.index.tz_convert("Asia/Kolkata")
    px[s] = {t.strftime("%H:%M"): float(c) for t, c in zip(ix, d["Close"])}
print("prices for", len(px), "missing", sorted(set(syms) - set(px)))

def price(s, i):
    p = px.get(s, {})
    for k in range(i, -1, -1):                     # last known price at or before minute i
        v = p.get(mins[k].strftime("%H:%M"))
        if v: return v
    return None

def charges(buy, sell, intraday):
    t = buy + sell; exch, sebi = 0.0000297 * t, t * 10 / 1e7
    if intraday: return 0.00025 * sell + exch + sebi + 0.00003 * buy + 0.18 * (exch + sebi)
    return 0.001 * t + exch + sebi + 0.00015 * buy + 0.18 * (exch + sebi) + 15.93

def run(confirm, out_after, first="10:30", last="15:00"):
    trades = []
    for s in syms:
        if s not in px: continue
        a = mem[s]; ins = outs = 0; pos = None
        for i, m in enumerate(mins):
            ins, outs = (ins + 1, 0) if a[i] else (0, outs + 1)
            hm = m.strftime("%H:%M")
            if pos and outs >= out_after:
                p = price(s, i)
                if p: trades.append(dict(pos, exit_t=hm, exit=p)); pos = None
            if not pos and ins >= confirm and first <= hm <= last:
                p = price(s, i)
                if p: pos = dict(sym=s, entry_t=hm, entry=p, qty=max(1, int(CAP // p)))
        if pos:
            trades.append(dict(pos, exit_t="open", exit=price(s, len(mins) - 1)))
    out = []
    for t in trades:
        b, sl = t["entry"] * t["qty"], t["exit"] * t["qty"]
        opn = t["exit_t"] == "open"
        ch = 0 if opn else charges(b, sl, True)
        hold = None if opn else (idx[t["exit_t"]] - idx[t["entry_t"]])
        out.append(dict(t, gross=round(sl - b, 2), ch=round(ch, 2), net=round(sl - b - ch, 2), hold=hold, open=opn))
    return out

def summ(tr, name):
    c = [t for t in tr if not t["open"]]; o = [t for t in tr if t["open"]]
    w = [t for t in c if t["net"] > 0]; gw = sum(t["net"] for t in w); gl = -sum(t["net"] for t in c if t["net"] <= 0)
    return dict(name=name, trades=len(tr), closed=len(c), open=len(o), win=round(len(w) / len(c) * 100, 1) if c else 0,
                gross=round(sum(t["gross"] for t in c)), charges=round(sum(t["ch"] for t in c)),
                realized=round(sum(t["net"] for t in c)), unrealized=round(sum(t["gross"] for t in o)),
                total=round(sum(t["net"] for t in c) + sum(t["gross"] for t in o)),
                pf=round(gw / gl, 2) if gl else None, avg_hold_min=round(sum(t["hold"] for t in c) / len(c), 1) if c else 0)

res = {"day": DAY, "variants": []}
N = run(5, 5)
res["variants"].append(summ(N, "N: 10:30-15:00, 5 in / 5 out (your rules)"))
for (ci, co, f, l, nm) in [(1, 1, "09:15", "15:30", "S rebuilt (check): 1 in / 1 out, all day"),
                           (5, 5, "09:15", "15:30", "5 in / 5 out, all day (no time filter)"),
                           (1, 1, "10:30", "15:00", "1 in / 1 out, 10:30-15:00"),
                           (10, 10, "10:30", "15:00", "10 in / 10 out, 10:30-15:00"),
                           (5, 15, "10:30", "15:00", "5 in / 15 out, 10:30-15:00")]:
    res["variants"].append(summ(run(ci, co, f, l), nm))
res["N_trades"] = sorted(N, key=lambda t: t["entry_t"])
json.dump(res, open(os.path.join(ROOT, f"research/minute_{DAY}.json"), "w"), indent=1)
for v in res["variants"]: print(v)
for t in res["N_trades"]: print(t["sym"], t["entry_t"], round(t["entry"], 2), "->", t["exit_t"], round(t["exit"], 2), "net", t["net"], "hold", t["hold"])
