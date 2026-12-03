import json, sys, os
sys.path.insert(0, os.path.dirname(__file__))
import scan
full = scan.CONFIG["scan_clause"]
tests = {
 "daily_cash": "( {cash} ( daily close > 100 ) )",
 "daily_57960": "( {57960} ( daily close > 100 ) )",
 "15min_57960": "( {57960} ( [0] 15 minute close > 100 ) )",
 "75min_57960": "( {57960} ( [0] 75 minute close > 100 ) )",
 "15min_rsi": "( {57960} ( [0] 15 minute rsi ( 14 ) > 60 ) )",
 "15min_wr": "( {57960} ( [0] 15 minute williams %r ( 14 ) > -80 ) )",
 "15min_stochrsi": "( {57960} ( [0] 15 minute stochrsi ( 14 ) >= 80 ) )",
 "full": full,
}
for k, c in tests.items():
    scan.CONFIG["scan_clause"] = c
    try:
        r = scan.fetch_chartink(); print(k, "OK", len(r))
    except Exception as e:
        print(k, "FAIL", e)
