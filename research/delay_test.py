"""
Free (5-min delayed) vs Premium (1-min delayed) Chartink, on real minute data.
Signals: minute membership rebuilt from S's trade log (as seen on FREE data, wall-clock).
Premium sees each signal 4 minutes earlier. Price-based exits are detected on a price that is
'delay' minutes old; the fill is the real price at the detection minute.
"""
import os, sys, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from edge_search_core import data, DAYS, HM, CAP, charges, edge

def sim(p, delay):
    shift = 5 - delay                                  # premium sees signals earlier
    res = {d: [] for d in DAYS}
    for (day, s), d in data.items():
        on0, c, prev = d["on"], d["c"], d["prev"]
        n = len(on0)
        on = on0[shift:] + [on0[-1]] * shift            # earlier view of the same signal
        ins = outs = 0; pos = None; traded = False
        for i in range(n):
            ins, outs = (ins + 1, 0) if on[i] else (0, outs + 1)
            seen = c[max(0, i - delay)]                # price visible on Chartink now
            real = c[i]                                # real market price now (fill)
            hm = HM[i]
            if pos:
                pos["hi"] = max(pos["hi"], seen)
                r = seen / pos["e"] - 1
                ex = (i == n - 1 or hm >= p.get("sq", "15:25")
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
                pos = {"e": real, "hi": real, "q": max(1, int(CAP // real))}; traded = True
    allv = [x for v in res.values() for x in v]
    w = [x for x in allv if x > 0]; l = [x for x in allv if x <= 0]
    return dict(trades=len(allv), win=round(len(w) / len(allv) * 100, 1) if allv else 0, edge=round(edge(allv), 2),
                net=round(sum(allv)), avgw=round(sum(w) / max(1, len(w))), avgl=round(-sum(l) / max(1, len(l))),
                per_day={k: round(edge(v), 2) for k, v in res.items()})

S = dict(maxchg=None, minchg=None, one=False, sl=None, trail=None, tgt=None)
strats = {
    "N  (5 in/5 out, 10:30-15:00)": dict(S, c=5, f="10:30", t="15:00", out=5, sq="15:25"),
    "N2 (trail 1.2 / tgt 2)":       dict(S, c=3, f="10:30", t="13:30", out=None, maxchg=4, trail=1.2, tgt=2.0),
    "N3 (stop 0.5 / tgt 1.5)":      dict(S, c=3, f="11:00", t="14:30", out=None, minchg=0.5, maxchg=4, one=True, sl=0.5, tgt=1.5),
}
out = {}
for name, p in strats.items():
    for label, dl in [("FREE (5 min)", 5), ("PREMIUM (1 min)", 1)]:
        r = sim(p, dl); out[f"{name} | {label}"] = r
        print(f"{name:32} {label:16} edge {r['edge']:>5} trades {r['trades']:>3} win {r['win']:>5}% net {r['net']:>7} avgW {r['avgw']} avgL {r['avgl']} {r['per_day']}")
json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "delay_test.json"), "w"), indent=1)
