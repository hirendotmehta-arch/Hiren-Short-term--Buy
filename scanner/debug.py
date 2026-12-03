import json, sys, os
sys.path.insert(0, os.path.dirname(__file__))
import scan
full = scan.CONFIG["scan_clause"]
print("CLAUSE:", scan.normalize_clause(full))
tests = {"full": full}
for k, c in tests.items():
    scan.CONFIG["scan_clause"] = c
    try:
        r = scan.fetch_chartink(); print(k, "OK", len(r))
    except Exception as e:
        print(k, "FAIL", e)
    import time; time.sleep(2)
