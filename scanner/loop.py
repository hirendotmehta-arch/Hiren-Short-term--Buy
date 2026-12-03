"""
Market-session loop for GitHub Actions (GitHub's cron is too unreliable on its own).
Runs scan.py every 5 minutes (at :01, :06, :11 ... so each 15-min candle is processed
~1 min after it closes), commits results, and stops after 15:46 IST.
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
        save()
        print("Session over.")
        break
    if (now.hour, now.minute) >= (9, 15):
        subprocess.run([sys.executable, "scanner/scan.py"], cwd=ROOT)
        save()
    if time.time() - start > MAX_RUNTIME:
        redispatch()
        break
    # sleep until next minute that is 1 mod 5 (9:31, 9:36 ...)
    now = datetime.now(IST)
    nxt = (now + timedelta(minutes=1)).replace(second=5, microsecond=0)
    while nxt.minute % 5 != 1:
        nxt += timedelta(minutes=1)
    time.sleep(max(5, (nxt - now).total_seconds()))
