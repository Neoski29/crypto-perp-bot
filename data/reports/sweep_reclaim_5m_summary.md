# Sweep → maker reclaim 5m (LIVE LOCKED)

- lb24 PRIMARY: 1000.0→885.5805 n=7 t/d=0.0389 WR=0.0 PF=0.0 Sharpe=-18.102 maxDD%=0.114419 fees=20.827 funding=-0.0659 first=2026-02-20T15:55:00+00:00 last=2026-06-05T18:50:00+00:00 lean=FAIL window≤Aug14=ok
- lb12 one-shot: 1000.0→924.9357 n=11 t/d=0.0611 WR=0.2727 PF=0.4597 Sharpe=-4.7041 maxDD%=0.098395 fees=32.9608 funding=-0.0612 first=2026-03-03T10:35:00+00:00 last=2026-07-14T18:15:00+00:00 lean=FAIL window≤Aug14=ok
- source: `{"BTCUSDT": "binance_usdm"}`
- lookbacks: [24, 12] ×5m (primary **24**)
- swing: Donchian N-bar max-high / min-low of prior N closed 5m (signal excluded). Sweep ≥0.15% then same-bar close reclaim.
- time-stop: 60m (45–60m band; 60m used)
- session: 07:00–20:00 UTC (London open→NY close)
- max entries/UTC day: 6
- TP +2.5R · BE+fees @ +1R · min stop 0.4% · risk 2% · lev 3× · hybrid OFF
- fees: maker 0.02% / taker 0.06%+1bp · stop force taker · funding on
- live orders: **false**
- H8b/fib A/B/C: **not re-run**
- live H8b 15m dashboard: **not stopped**
