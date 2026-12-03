import json, sys, os, re, requests
sys.path.insert(0, os.path.dirname(__file__))
import scan
s = requests.Session(); s.headers["User-Agent"] = scan.UA
home = s.get("https://chartink.com/screener/", timeout=30)
tok = re.search(r'<meta\s+name="csrf-token"\s+content="([^"]+)"', home.text).group(1)
clause = scan.normalize_clause(scan.CONFIG["scan_clause"])
for url in ["https://chartink.com/backtest/process"]:
    r = s.post(url, data={"scan_clause": clause}, headers={"X-CSRF-TOKEN": tok, "X-Requested-With": "XMLHttpRequest", "Referer": "https://chartink.com/screener/"}, timeout=60)
    print(url, r.status_code, len(r.text))
    j = r.json(); m = j["metaData"][0]
    for k, v in m.items():
        print("META", k, type(v).__name__, json.dumps(v)[:250])
    print("GROUP0", json.dumps(j["groupData"][0])[-300:])
    print("LINK", j["link"], "BASE", j["baseTime"])
