# Level-stack magnets 5m — H9 (LIVE LOCKED)

- LN 90m PRIMARY: 1000.0→565.4182 n=276 t/d=1.5333 WR=0.442 PF=0.7607 Sharpe=-1.6989 maxDD%=0.479313 fees=668.5456 funding=0.0488 first=2026-02-16T20:05:00+00:00 last=2026-08-14T12:15:00+00:00 lean=FAIL window≤Aug14=ok
- LN 60m one-shot: 1000.0→480.3335 n=264 t/d=1.4667 WR=0.4356 PF=0.6406 Sharpe=-2.8697 maxDD%=0.54328 fees=606.5093 funding=-0.1438 first=2026-02-16T19:35:00+00:00 last=2026-08-14T11:45:00+00:00 lean=FAIL window≤Aug14=ok
- headline: LN 90m HEADLINE: 1000.0→565.4182 n=276 t/d=1.5333 WR=0.442 PF=0.7607 Sharpe=-1.6989 maxDD%=0.479313 fees=668.5456 funding=0.0488 first=2026-02-16T20:05:00+00:00 last=2026-08-14T12:15:00+00:00 lean=FAIL window≤Aug14=ok
- time-stop: 90m kept (60m not clearly better) — headline uses 90m
- source: `{"BTCUSDT": "binance_usdm"}`
- levels: prior-day H/L + prior-week ISO H/L + Asia 00:00–07:00 UTC (today's Asia only after 07:00; else prior Asia)
- entry: first reclaim (pierce then close back through). LIMIT at level. No VWAP. Not fib.
- time-stop band: 60–90m · headline **90m**
- session: 07:00–20:00 UTC (London open→NY close)
- max entries/UTC day: 6
- TP +2.5R · BE+fees @ +1R · stop max(0.5%, 1×ATR5m) · risk 2% · lev 3× · hybrid OFF
- fees: maker 0.02% / taker 0.06%+1bp · stop force taker · funding on
- live orders: **false**
- H8b/fib + sweep-reclaim: **not re-run**
- live H8b 15m dashboard: **not stopped**
