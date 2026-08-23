# H8b 15m MEXC API fee stress (LIVE LOCKED)

- original maker0.02/taker0.06: 1000.0→945.8558 n=30 t/d=0.1648 WR=0.5333 PF=0.804 Sharpe=-1.2163 maxDD%=0.106782 fees$=80.4094 funding$=0.1428 first=2026-02-17T03:40:00+00:00 last=2026-07-07T05:10:00+00:00 lean=FAIL (net_plus, pf_ge_1_25) window≤Aug14=ok
- MEXC API maker0.06/taker0.08: 1000.0→857.2145 n=30 t/d=0.1648 WR=0.5333 PF=0.4486 Sharpe=-4.983 maxDD%=0.153936 fees$=119.2886 funding$=0.1186 first=2026-02-17T03:40:00+00:00 last=2026-07-07T05:10:00+00:00 lean=FAIL (net_plus, pf_ge_1_25) window≤Aug14=ok
- API-fee stress FAIL vs original (both lean FAIL).
- source: `{"BTCUSDT": "binance_usdm"}`
- live orders: **false**
