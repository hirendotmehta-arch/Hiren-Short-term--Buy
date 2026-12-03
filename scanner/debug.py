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
    try:
        j = r.json()
        def show(o, p="", d=0):
            if d > 3: return
            if isinstance(o, dict):
                for k, v in list(o.items())[:12]:
                    print(p + str(k), type(v).__name__, (len(v) if hasattr(v, "__len__") else v))
                    show(v, p + "  ", d + 1)
            elif isinstance(o, list) and o:
                print(p + "[0]:", json.dumps(o[0])[:300]); print(p + "[-1]:", json.dumps(o[-1])[:300])
        show(j)
    except Exception as e:
        print("not json", r.text[:300])
