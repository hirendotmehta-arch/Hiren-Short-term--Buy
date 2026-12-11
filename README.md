# Hiren Buy Shortterm – 15-min Scan Logger

Runs the Chartink scan **"Hiren Buy shortterm"** (Nifty 500, all conditions must pass) every 15 minutes
during market hours using GitHub Actions, stores every result, and shows it in a mobile app (GitHub Pages PWA).

## How it works
- `.github/workflows/scan.yml` – runs every 5 min on weekdays; the script scans only 9:15–15:30 IST.
  The last run inside each 15-min candle is kept (closest to candle close).
- `scanner/scan.py` – pulls Chartink backtest (last 160 candles) + live prices, stores history in `data/`, builds `docs/data.json`.
- `docs/` – the app (Strong now · All · Timeline). Install from Chrome → *Install app*.
- `scanner/record_prices.py` – after each session saves 1-minute prices (scan stocks + Nifty) to `data/prices1m/` for research.
- `config.json` – scan condition, alert streak, NSE holidays, paper strategies A–D and charges.
- `scanner/paper.py` – paper trading: S (screener, every 1 min), C (benchmark, 15-min candles), N (5-min confirmation, 10:30–15:00), N2 (trailing exit), N3 (tight stop); trades in `data/paper/`.

## App
`https://hirendotmehta-arch.github.io/Hiren-Short-term--Buy/docs/`

## Test manually
Actions → **Scan every 15 min** → *Run workflow* → tick **force** → Run.

## Optional Telegram alert
Settings → Secrets and variables → Actions → add `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`.
Alert fires when a stock is in the scan `alert_streak` candles in a row.
