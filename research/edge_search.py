"""
Edge search for strategy N-style rules on real minute data.

Signals : minute-level screener membership rebuilt from strategy S's trade log
          (S buys when a stock appears, sells when it disappears, checked every minute).
Prices  : Yahoo Finance 1-minute OHLCV (real market prices). Fill = close of the decision minute.
All trades are squared off at 15:25 (intraday) so days are comparable. Intraday charges.
Edge = gross net-wins / gross net-losses  (= (win/loss count) x (avg win / avg loss)).
Robust score = the LOWER edge of the two days (guards against fitting one lucky day).
"""
import csv, itertools, json, os, sys, time
from datetime import datetime, timedelta
import yfinance as yf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DAYS = sys.argv[1:] or ["2026-12-04", "2026-12-07"]
CAP = 50000
F = "%Y-%m-%d %H:%M:%S"
rows = list(csv.DictReader(open(os.path.join(ROOT, "data/paper/trades_S.csv"))))

def minutes(day):
    t0 = datetime.strptime(day + " 09:15", "%Y-%m-%d %H:%M")
    return [t0 + timedelta(minutes=i) for i in range(371)]   # 09:15 .. 15:25

data = {}   # (day, sym) -> dict(on, c, v, vwap, prev)
syms_all = set()
for day in DAYS:
    mins = minutes(day)
    for r in rows:
        if r["entry_time"][:10] != day:
            continue
        a = datetime.strptime(r["entry_time"], F) - timedelta(minutes=5)
        b = datetime.strptime(r["signal_time"], F) if r["status"] == "CLOSED" and r["signal_time"][:10] == day else mins[-1] + timedelta(minutes=1)
        d = data.setdefault((day, r["symbol"]), {"on": [False] * len(mins)})
        for i, m in enumerate(mins):
            if a <= m + timedelta(seconds=30) < b:
                d["on"][i] = True
        syms_all.add(r["symbol"])
syms_all = sorted(syms_all)
print("days", DAYS, "symbol-days", len(data), "symbols", len(syms_all))

start = min(DAYS); end = (datetime.strptime(max(DAYS), "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
m1 = yf.download([s + ".NS" for s in syms_all], start=start, end=end, interval="1m", group_by="ticker",
                 progress=False, threads=True, auto_adjust=False)
d1 = yf.download([s + ".NS" for s in syms_all], period="1mo", interval="1d", group_by="ticker",
                 progress=False, threads=True, auto_adjust=False)
for (day, s), d in list(data.items()):
    try:
        x = m1[s + ".NS"].dropna(subset=["Close"])
        dd = d1[s + ".NS"].dropna(subset=["Close"])
    except KeyError:
        del data[(day, s)]; continue
    ix = x.index.tz_convert("Asia/Kolkata")
    bym = {t.strftime("%H:%M"): (float(c), float(v)) for t, d_, c, v in zip(ix, ix, x["Close"], x["Volume"]) if t.strftime("%Y-%m-%d") == day}
    prevs = [float(c) for t, c in zip(dd.index, dd["Close"]) if t.strftime("%Y-%m-%d") < day]
    if not bym or not prevs:
        del data[(day, s)]; continue
    closes, vw = [], []
    last = None; pv = vv = 0.0
    for m in minutes(day):
        c, v = bym.get(m.strftime("%H:%M"), (last, 0.0))
        if c is None:
            c = next(iter(bym.values()))[0]
        last = c; pv += c * v; vv += v
        closes.append(c); vw.append(pv / vv if vv else c)
    d.update(c=closes, vwap=vw, prev=prevs[-1])
print("with prices", len(data))

HM = [m.strftime("%H:%M") for m in minutes(DAYS[0])]

def charges(buy, sell):
    t = buy + sell; exch, sebi = 0.0000297 * t, t * 10 / 1e7
    return 0.00025 * sell + exch + sebi + 0.00003 * buy + 0.18 * (exch + sebi)

def sim(p):
    out = {day: [] for day in DAYS}
    for (day, s), d in data.items():
        on, c, vw, prev = d["on"], d["c"], d["vwap"], d["prev"]
        ins = outs = 0; pos = None; traded = False
        for i in range(len(on)):
            ins, outs = (ins + 1, 0) if on[i] else (0, outs + 1)
            px = c[i]; hm = HM[i]
            if pos:
                pos["hi"] = max(pos["hi"], px)
                r = px / pos["e"] - 1
                ex = (i == len(on) - 1
                      or (p["out"] and outs >= p["out"])
                      or (p["sl"] and r <= -p["sl"] / 100)
                      or (p["trail"] and px <= pos["hi"] * (1 - p["trail"] / 100) and pos["hi"] > pos["e"])
                      or (p["tgt"] and r >= p["tgt"] / 100))
                if ex:
                    q = pos["q"]; g = (px - pos["e"]) * q
                    out[day].append(g - charges(pos["e"] * q, px * q)); pos = None
                    continue
            if not pos and ins >= p["c"] and p["f"] <= hm <= p["t"] and not (p["one"] and traded):
                chg = (px / prev - 1) * 100
                if p["vwap"] and px < vw[i]: continue
                if p["maxchg"] is not None and chg > p["maxchg"]: continue
                if p["minchg"] is not None and chg < p["minchg"]: continue
                pos = {"e": px, "hi": px, "q": max(1, int(CAP // px))}; traded = True
    return out

def edge(nets):
    w = sum(x for x in nets if x > 0); l = -sum(x for x in nets if x <= 0)
    return (w / l) if l else (99.0 if w else 0.0)

def score(p, minper=5):
    res = sim(p)
    per = {day: (len(v), round(edge(v), 2), round(sum(v))) for day, v in res.items()}
    allv = [x for v in res.values() for x in v]
    ok = all(n >= minper for n, _, _ in per.values())
    return dict(p=p, edge=round(edge(allv), 2), robust=min(e for _, e, _ in per.values()) if ok else -1,
                trades=len(allv), win=round(sum(x > 0 for x in allv) / len(allv) * 100, 1) if allv else 0,
                net=round(sum(allv)), avgw=round(sum(x for x in allv if x > 0) / max(1, sum(x > 0 for x in allv))),
                avgl=round(-sum(x for x in allv if x <= 0) / max(1, sum(x <= 0 for x in allv))), per_day=per)

t0 = time.time()
base = dict(c=5, f="10:30", t="15:00", vwap=False, maxchg=None, minchg=None, one=False, out=5, sl=None, trail=None, tgt=None)
results = {"baseline_N_intraday": score(base)}
print("BASELINE", results["baseline_N_intraday"])

# stage 1: entry filters with N's exit
stage1 = []
for c, (f, t), vwap, maxchg, minchg, one in itertools.product(
        [3, 5, 10, 15], [("10:30", "15:00"), ("10:30", "13:30"), ("11:00", "14:30"), ("09:45", "15:00")],
        [False, True], [None, 2, 4], [None, 0.5], [False, True]):
    stage1.append(score(dict(base, c=c, f=f, t=t, vwap=vwap, maxchg=maxchg, minchg=minchg, one=one)))
stage1.sort(key=lambda r: (r["robust"], r["edge"]), reverse=True)
print("stage1 done", len(stage1), round(time.time() - t0), "s")

# stage 2: exits on the 8 most robust entry setups
stage2 = []
for r in stage1[:8]:
    for out, sl, trail, tgt in itertools.product([5, 10, 20, None], [None, 0.5, 0.75, 1.0],
                                                 [None, 0.5, 0.8, 1.2], [None, 1.0, 1.5, 2.0, 3.0]):
        stage2.append(score(dict(r["p"], out=out, sl=sl, trail=trail, tgt=tgt)))
stage2.sort(key=lambda r: (r["robust"], r["edge"]), reverse=True)
print("stage2 done", len(stage2), round(time.time() - t0), "s")

def show(r):
    p = r["p"]
    return (f"edge {r['edge']:>5} robust {r['robust']:>5} trades {r['trades']:>3} win {r['win']:>5}% net {r['net']:>7} "
            f"avgW {r['avgw']} avgL {r['avgl']} | c{p['c']} {p['f']}-{p['t']} vwap={p['vwap']} maxchg={p['maxchg']} "
            f"minchg={p['minchg']} one={p['one']} out={p['out']} sl={p['sl']} trail={p['trail']} tgt={p['tgt']} | {r['per_day']}")

print("=== TOP STAGE 1 (entry filters) ===")
for r in stage1[:10]: print(show(r))
print("=== TOP STAGE 2 (entry + exits), ranked by worse day ===")
for r in stage2[:20]: print(show(r))
print("=== HIGHEST EDGE with >= 20 trades ===")
for r in sorted([r for r in stage2 if r["trades"] >= 20], key=lambda r: r["edge"], reverse=True)[:10]: print(show(r))
results.update(stage1_top=stage1[:30], stage2_top=stage2[:60])
json.dump(results, open(os.path.join(ROOT, "research/edge_search.json"), "w"), indent=1, default=str)
