"""
Market-session loop for GitHub Actions (GitHub's cron is too unreliable on its own).
Every minute: 1-min screener check (scan.py --quick). Every 5 min (:01, :06 ...): full sync,
candle strategies and commit of results. and stops after 15:46 IST.
If the job gets close to GitHub's 6-hour limit it re-dispatches this workflow to continue.
"""
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
STOP = (15, 46)
MAX_RUNTIME = 5 * 3600 + 30 * 60
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
start = time.time()


def sh(cmd):
    return subprocess.run(cmd, shell=True, cwd=ROOT, capture_output=True, text=True)


def save():
    sh("git add data docs")
    if sh("git diff --cached --quiet").returncode == 0:
        return
    sh(f'git commit -m "scan {datetime.now(IST):%Y-%m-%d %H:%M}"')
    for _ in range(3):
        sh("git pull --rebase -X ours")
        if sh("git push").returncode == 0:
            return
        time.sleep(5)
    print("push failed")


def after_stop(now):
    return (now.hour, now.minute) >= STOP


def redispatch():
    repo = os.environ["GITHUB_REPOSITORY"]
    r = sh(f"gh api -X POST repos/{repo}/actions/workflows/scan.yml/dispatches -f ref=main")
    print("re-dispatched:", r.returncode, r.stderr[:200])


while True:
    now = datetime.now(IST)
    if now.weekday() >= 5 or after_stop(now):
        r = subprocess.run([sys.executable, "scanner/scan.py", "--force"], cwd=ROOT)  # final sync + fill pending orders
        if now.weekday() < 5:
            subprocess.run([sys.executable, "scanner/record_prices.py"], cwd=ROOT)   # save today's 1-min prices
        save()
        print("Session over.")
        break
    if (now.hour, now.minute) >= (9, 15):
        if now.minute % 5 == 1:          # full sync + candle strategies + save, every 5 min
            subprocess.run([sys.executable, "scanner/scan.py"], cwd=ROOT)
            save()
        else:                            # 1-minute screener check
            subprocess.run([sys.executable, "scanner/scan.py", "--quick"], cwd=ROOT)
    if time.time() - start > MAX_RUNTIME:
        redispatch()
        break
    # sleep until the start of the next minute (+5 s)
    now = datetime.now(IST)
    nxt = (now + timedelta(minutes=1)).replace(second=5, microsecond=0)
    time.sleep(max(1, (nxt - now).total_seconds()))
