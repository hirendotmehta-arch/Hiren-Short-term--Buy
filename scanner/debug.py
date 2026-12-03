import json, sys, os
sys.path.insert(0, os.path.dirname(__file__))
import scan
full = scan.CONFIG["scan_clause"]
tests = {
 "latest_rsi": "( {57960} ( latest rsi( 14 ) > 60 ) )",
 "daily_rsi_nospace": "( {57960} ( daily rsi( 14 ) > 60 ) )",
 "cash_daily_rsi": "( {cash} ( daily rsi( 14 ) > 60 ) )",
 "daily_ema": "( {57960} ( daily close > daily ema( daily close , 20 ) ) )",
 "daily_macd": "( {57960} ( daily macd line( 26 , 12 , 9 ) > daily macd signal( 26 , 12 , 9 ) ) )",
 "daily_bb": "( {57960} ( daily close > daily upper bollinger band( 20 , 2 ) ) )",
 "daily_adx": "( {57960} ( daily adx di positive( 14 ) > daily adx di negative( 14 ) ) )",
}
for k, c in tests.items():
    scan.CONFIG["scan_clause"] = c
    try:
        r = scan.fetch_chartink(); print(k, "OK", len(r))
    except Exception as e:
        print(k, "FAIL", e)
    import time; time.sleep(2)
