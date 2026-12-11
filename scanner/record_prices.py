"""
Nightly 1-minute price recorder (data only; changes no strategy).
Saves Yahoo Finance 1-minute OHLCV for every stock that appeared in the scan or was traded on a
day, plus Nifty 50 (^NSEI), to data/prices1m/YYYY-MM-DD.csv.gz.
Yahoo keeps 1-minute data for ~30 days only, so this keeps it for later research.
Usage: python scanner/record_prices.py [YYYY-MM-DD ...] [--force]   (default: today, IST)
"""
import csv, glob, gzip, os, sys
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "prices1m")
IST = timezone(timedelta(hours=5, minutes=30))


def symbols_for(day):
    s = set()
    with open(os.path.join(ROOT, "data", "hits.csv"), newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["candle"][:10] == day:
                s.add(r["symbol"])
    for path in glob.glob(os.path.join(ROOT, "data", "paper", "trades_*.csv")):
        with open(path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if day in (r.get("entry_time", "")[:10], r.get("exit_time", "")[:10]) or \
                        (r.get("status") != "CLOSED" and r.get("entry_time", "")[:10] <= day):
                    s.add(r["symbol"])
    sig = os.path.join(ROOT, "data", "paper", "signals_live.csv")
    if os.path.exists(sig):
        with open(sig, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r["candle"][:10] == day:
                    s.update(r["symbols"].split())
    return sorted(x for x in s if x)


def record(day, force=False):
    import yfinance as yf
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, f"{day}.csv.gz")
    if os.path.exists(path) and not force:
        print(day, "already recorded"); return
    syms = symbols_for(day)
    if not syms:
        print(day, "no symbols"); return
    nxt = (datetime.strptime(day, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
    tickers = [s + ".NS" for s in syms] + ["^NSEI"]
    df = yf.download(tickers, start=day, end=nxt, interval="1m", group_by="ticker",
                     progress=False, threads=True, auto_adjust=False)
    rows = 0
    with gzip.open(path, "wt", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["time", "symbol", "open", "high", "low", "close", "volume"])
        for t in tickers:
            try:
                d = df[t].dropna(subset=["Close"])
            except KeyError:
                continue
            name = "NIFTY50" if t == "^NSEI" else t[:-3]
            for ts, o, h, l, c, v in zip(d.index.tz_convert("Asia/Kolkata"), d["Open"], d["High"], d["Low"], d["Close"], d["Volume"]):
                w.writerow([ts.strftime("%Y-%m-%d %H:%M"), name, round(float(o), 2), round(float(h), 2),
                            round(float(l), 2), round(float(c), 2), int(v)])
                rows += 1
    print(f"{day}: {len(syms)} symbols + Nifty, {rows} rows -> {os.path.relpath(path, ROOT)}")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    days = args or [datetime.now(IST).strftime("%Y-%m-%d")]
    for d in days:
        try:
            record(d, "--force" in sys.argv)
        except Exception as e:  # must never break the scan session
            print(d, "price recording failed:", e)
