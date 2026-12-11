"""
Market-regime filter test on all days with minute-level screener data (rebuilt from S's trades).
Realistic delay: signals as seen on FREE Chartink, price-based exits detected on 5-min-old price,
fill = real price at detection. Intraday (square-off 15:25). Intraday charges.
Nifty filter at entry (real-time index data, which a trader can see live on any broker app):
  open  : Nifty above today's open
  ema   : Nifty above its 30-minute EMA (1-min closes)
  both  : both
"""
import os, sys, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from edge_search_core import data, DAYS, HM, CAP, charges, edge, minutes
import yfinance as yf
from datetime import datetime, timedelta

nf = yf.download("^NSEI", start=min(DAYS), end=(datetime.strptime(max(DAYS), "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d"),
                 interval="1m", progress=False, auto_adjust=False)
nf.index = nf.index.tz_convert("Asia/Kolkata")
NIF = {}
for day in DAYS:
    s = {t.strftime("%H:%M"): float(v) for t, v in zip(nf.index, nf["Close"].squeeze()) if t.strftime("%Y-%m-%d") == day}
    arr, last = [], None
    for m in minutes(day):
        last = s.get(m.strftime("%H:%M"), last) or next(iter(s.values()))
        arr.append(last)
    ema, e = [], arr[0]; k = 2 / (30 + 1)
    for v in arr:
        e = v * k + e * (1 - k); ema.append(e)
    NIF[day] = (arr, ema, arr[0])

def sim(p, delay=5):
    res = {d: [] for d in DAYS}
    for (day, s), d in data.items():
        on, c, prev = d["on"], d["c"], d["prev"]
        na, ne, no = NIF[day]
        n = len(on); ins = outs = 0; pos = None; traded = False
        for i in range(n):
            ins, outs = (ins + 1, 0) if on[i] else (0, outs + 1)
            seen, real, hm = c[max(0, i - delay)], c[i], HM[i]
            if pos:
                pos["hi"] = max(pos["hi"], seen); r = seen / pos["e"] - 1
                mkt_exit = p.get("mexit") and na[i] < no
                ex = (i == n - 1 or hm >= "15:25" or mkt_exit
                      or (p["out"] and outs >= p["out"])
                      or (p["sl"] and r <= -p["sl"] / 100)
                      or (p["trail"] and pos["hi"] > pos["e"] and seen <= pos["hi"] * (1 - p["trail"] / 100))
                      or (p["tgt"] and r >= p["tgt"] / 100))
                if ex:
                    q = pos["q"]; res[day].append((real - pos["e"]) * q - charges(pos["e"] * q, real * q)); pos = None
                    continue
            if not pos and ins >= p["c"] and p["f"] <= hm <= p["t"] and not (p["one"] and traded):
                chg = (seen / prev - 1) * 100
                if p["maxchg"] is not None and chg > p["maxchg"]: continue
                if p["minchg"] is not None and chg < p["minchg"]: continue
                mf = p.get("mkt")
                if mf in ("open", "both") and na[i] <= no: continue
                if mf in ("ema", "both") and na[i] <= ne[i]: continue
                pos = {"e": real, "hi": real, "q": max(1, int(CAP // real))}; traded = True
    allv = [x for v in res.values() for x in v]
    w = [x for x in allv if x > 0]; l = [x for x in allv if x <= 0]
    per = {k[5:]: (len(v), round(sum(v))) for k, v in res.items()}
    return dict(trades=len(allv), win=round(len(w) / len(allv) * 100, 1) if allv else 0, edge=round(edge(allv), 2),
                net=round(sum(allv)), pos_days=sum(1 for v in res.values() if sum(v) > 0), per=per)

B = dict(maxchg=None, minchg=None, one=False, sl=None, trail=None, tgt=None)
strats = {
    "N ": dict(B, c=5, f="10:30", t="15:00", out=5),
    "N2": dict(B, c=3, f="10:30", t="13:30", out=None, maxchg=4, trail=1.2, tgt=2.0),
    "N3": dict(B, c=3, f="11:00", t="14:30", out=None, minchg=0.5, maxchg=4, one=True, sl=0.5, tgt=1.5),
    "N3 wider stop 1%": dict(B, c=3, f="11:00", t="14:30", out=None, minchg=0.5, maxchg=4, one=True, sl=1.0, tgt=1.5),
}
out = {}
print("days", DAYS)
for name, p in strats.items():
    for mf, mexit in [(None, False), ("open", False), ("ema", False), ("both", False), ("both", True)]:
        r = sim(dict(p, mkt=mf, mexit=mexit))
        lbl = f"{name:18} filter={str(mf):5} exit-if-Nifty<open={mexit!s:5}"
        out[lbl] = r
        print(f"{lbl} edge {r['edge']:>5} trades {r['trades']:>4} win {r['win']:>5}% net {r['net']:>7} +days {r['pos_days']}/{len(DAYS)} {r['per']}")
json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "regime_test.json"), "w"), indent=1)
