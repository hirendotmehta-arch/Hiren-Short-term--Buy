import yfinance as yf
d = yf.download("^NSEI", period="2mo", interval="1d", progress=False, auto_adjust=False)
c = d["Close"].squeeze(); o = d["Open"].squeeze()
ma20 = c.rolling(20).mean()
for t in d.index[-10:]:
    i = list(d.index).index(t)
    print(t.date(), f"open {o.iloc[i]:.0f} close {c.iloc[i]:.0f} day {((c.iloc[i]/c.iloc[i-1])-1)*100:+.2f}% intraday(open->close) {((c.iloc[i]/o.iloc[i])-1)*100:+.2f}% vs20dma {((c.iloc[i]/ma20.iloc[i])-1)*100:+.2f}%")
m = yf.download("^NSEI", period="10d", interval="15m", progress=False, auto_adjust=False)
m.index = m.index.tz_convert("Asia/Kolkata")
cl = m["Close"].squeeze()
for day in sorted({t.date() for t in m.index})[-6:]:
    s = cl[[t.date() == day for t in m.index]]
    hi = s.idxmax().strftime("%H:%M"); lo = s.idxmin().strftime("%H:%M")
    am = s[[t.strftime("%H:%M") <= "10:30" for t in s.index]]
    print(day, f"first 15m {s.iloc[0]:.0f} 10:30 {am.iloc[-1]:.0f} close {s.iloc[-1]:.0f} | high at {hi}, low at {lo} | 10:30->close {((s.iloc[-1]/am.iloc[-1])-1)*100:+.2f}%")
