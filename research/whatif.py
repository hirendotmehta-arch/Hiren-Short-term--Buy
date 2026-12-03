"""
What-if research on stored scan history (data/hits.csv + data/candles.txt).
Prices: Yahoo Finance 15-min bars. Signal judged at candle CLOSE, fill at NEXT candle OPEN.
"""
import csv, json, os, sys, itertools
from collections import defaultdict
import pandas as pd
import yfinance as yf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CAP = 50000
candles = sorted(x for x in open(os.path.join(ROOT, "data/candles.txt")).read().split("\n") if x)
hits = list(csv.DictReader(open(os.path.join(ROOT, "data/hits.csv"))))
mem = defaultdict(set); info = {}
for h in hits:
    mem[h["symbol"]].add(h["candle"]); info[h["symbol"]] = (h["sector"], h["cap"])
syms = sorted(mem)
print("candles", len(candles), candles[0], "->", candles[-1], "symbols", len(syms))

df = yf.download([s + ".NS" for s in syms], period="30d", interval="15m", group_by="ticker",
                 progress=False, threads=True, auto_adjust=False)
px = {}
for s in syms:
    try:
        d = df[s + ".NS"].dropna(subset=["Open"])
    except KeyError:
        continue
    idx = d.index.tz_convert("Asia/Kolkata") if d.index.tz is not None else d.index.tz_localize("UTC").tz_convert("Asia/Kolkata")
    px[s] = {t.strftime("%Y-%m-%d %H:%M"): (float(o), float(c)) for t, o, c in zip(idx, d["Open"], d["Close"])}
print("price series", len(px), "missing", sorted(set(syms) - set(px))[:20])

def charges(buy, sell, intraday):
    t = buy + sell
    exch, sebi = 0.0000297 * t, t * 10 / 1e7
    if intraday:
        return 0.00025 * sell + exch + sebi + 0.00003 * buy + 0.18 * (exch + sebi)
    return 0.001 * t + exch + sebi + 0.00015 * buy + 0.18 * (exch + sebi) + 15.93

def run(confirm=1, out_after=1, last_entry="15:15", intraday_only=False, min_price=0, start=None):
    trades = []
    cs = [c for c in candles if not start or c >= start]
    for s in syms:
        if s not in px: continue
        p = px[s]; ins = outs = 0; pos = None
        for i, c in enumerate(cs[:-1]):
            nxt = cs[i + 1]
            inn = c in mem[s]
            ins = ins + 1 if inn else 0
            outs = 0 if inn else outs + 1
            if nxt not in p: continue
            op = p[nxt][0]
            eod = c[11:] == "15:15"
            if pos and (outs >= out_after or (intraday_only and c[11:] == "15:00")):
                trades.append(dict(pos, exit_c=nxt, exit=op if not (intraday_only and c[11:]=="15:00") else p.get(nxt, (op, op))[1] ))
                pos = None
            if not pos and ins >= confirm and c[11:] <= last_entry and op >= min_price and not (intraday_only and c[11:] >= "15:00"):
                q = max(1, int(CAP // op))
                pos = dict(sym=s, entry_c=nxt, entry=op, qty=q)
        if pos:
            last = [k for k in cs if k in p][-1]
            trades.append(dict(pos, exit_c=last, exit=p[last][1], open=True))
    res = []
    for t in trades:
        b, sl = t["entry"] * t["qty"], t["exit"] * t["qty"]
        intra = t["entry_c"][:10] == t["exit_c"][:10]
        ch = charges(b, sl, intra)
        hold = cs.index(t["exit_c"]) - cs.index(t["entry_c"]) if t["exit_c"] in cs else 0
        res.append(dict(t, gross=sl - b, ch=ch, net=sl - b - ch, hold=hold, intra=intra, sector=info[t["sym"]][0]))
    return res

def stats(r, name):
    n = len(r); w = [x for x in r if x["net"] > 0]
    gw = sum(x["net"] for x in w); gl = -sum(x["net"] for x in r if x["net"] <= 0)
    return dict(name=name, trades=n, win=round(len(w) / n * 100, 1) if n else 0,
                gross=round(sum(x["gross"] for x in r)), charges=round(sum(x["ch"] for x in r)),
                net=round(sum(x["net"] for x in r)), pf=round(gw / gl, 2) if gl else None,
                per_trade=round(sum(x["net"] for x in r) / n) if n else 0,
                avg_hold=round(sum(x["hold"] for x in r) / n, 1) if n else 0,
                intraday_pct=round(sum(x["intra"] for x in r) / n * 100) if n else 0)

out = {"period": [candles[0], candles[-1]], "variants": []}
for conf, oa in itertools.product([1, 2, 3, 4], [1, 2, 3]):
    out["variants"].append(stats(run(conf, oa), f"enter after {conf} candle(s), exit after {oa} out"))
for le in ["14:30", "13:00"]:
    out["variants"].append(stats(run(2, 2, last_entry=le), f"confirm2/out2, no entry after {le}"))
out["variants"].append(stats(run(2, 2, intraday_only=True), "confirm2/out2, intraday only (exit by 15:15)"))
out["variants"].append(stats(run(3, 2, intraday_only=True), "confirm3/out2, intraday only"))
out["variants"].append(stats(run(2, 2, min_price=200), "confirm2/out2, price >= 200"))
base = run(1, 1)
out["today_check"] = stats([x for x in base if x["entry_c"] >= "2026-12-03"], "current rules, 03-Dec only")
best = max(out["variants"], key=lambda v: v["net"])
out["best"] = best
# breakdowns for current rules and for confirm2/out2
for key, r in [("current", base), ("c2o2", run(2, 2))]:
    bysec = defaultdict(lambda: [0, 0.0]); byday = defaultdict(lambda: [0, 0.0])
    for x in r:
        bysec[x["sector"]][0] += 1; bysec[x["sector"]][1] += x["net"]
        byday[x["exit_c"][:10]][0] += 1; byday[x["exit_c"][:10]][1] += x["net"]
    out[key + "_sector"] = sorted(([k, v[0], round(v[1])] for k, v in bysec.items()), key=lambda z: -z[2])
    out[key + "_day"] = sorted([k, v[0], round(v[1])] for k, v in byday.items())
json.dump(out, open(os.path.join(ROOT, "research/whatif.json"), "w"), indent=1)
for v in out["variants"]: print(v)
print("TODAY", out["today_check"]); print("C2O2 DAYS", out["c2o2_day"]); print("CUR DAYS", out["current_day"])
