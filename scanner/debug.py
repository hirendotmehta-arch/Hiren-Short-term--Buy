import json, sys, os
sys.path.insert(0, os.path.dirname(__file__))
import scan
full = scan.CONFIG["scan_clause"]
tests = {
 "daily_rsi": "( {57960} ( daily rsi ( 14 ) > 60 ) )",
 "daily_cci": "( {57960} ( daily cci ( 50 ) > 0 ) )",
 "15_rsi_noidx": "( {57960} ( 15 minute rsi ( 14 ) > 60 ) )",
 "15_rsi_1ago": "( {57960} ( [-1] 15 minute rsi ( 14 ) > 60 ) )",
 "15_sma": "( {57960} ( [0] 15 minute close > [0] 15 minute sma ( close , 20 ) ) )",
 "75_rsi": "( {57960} ( [0] 75 minute rsi ( 14 ) > 60 ) )",
 "1h_rsi": "( {57960} ( [0] 1 hour rsi ( 14 ) > 60 ) )",
}
for k, c in tests.items():
    scan.CONFIG["scan_clause"] = c
    try:
        r = scan.fetch_chartink(); print(k, "OK", len(r))
    except Exception as e:
        print(k, "FAIL", e)
