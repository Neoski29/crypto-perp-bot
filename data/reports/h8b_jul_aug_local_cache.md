# H8b Jul–Aug local-cache packet (LIVE LOCKED)

Fast path: JSON cache only. No OHLCV download. No Mac / live orders.
Strategy: H8b `signal_15m_maker` (fib618 maker / fib786 stop), Toronto PR#16 / `76b0d0e` undersize-to-fit.

## ONE packet

```
H8b signal_15m_maker LOCAL CACHE PACKET
  n trades              0
  win rate              n/a
  net P&L $             0.0
  PF                    n/a
  max DD%               0.0
  avg profit/trade      n/a
  median                n/a
  best / worst          n/a / n/a
  undersized vs full 2% 0 / 0
  equity end            1076.0
  start equity used     1076.0
  data path             data/cache/BTCUSDT_5m_2026-07-10_2026-08-16.json
  bar count             10656
```

## Knobs

- fill_rule: `signal_15m_maker`
- fees: maker 0.0600% / taker 0.0800%
- sizing: prefer full 2% @ ≤3×; else size to avail (eff risk <2%)
- caps: max 1/UTC day · min stop 0.4% · BE@1R · TP +2.5R · 90m time-stop
- start equity: **$1076** (not $1000)
- entry window: 2026-07-15 → 2026-08-15 UTC inclusive
- warmup: Jul 10 → Jul 15 bars only (no entries)
- cache: `data/cache/BTCUSDT_5m_2026-07-10_2026-08-16.json` · 10656 bars · source `binance_usdm_local_cache`
- exit reasons: {}
- skipped live gates: 0
- skip histogram (15m closes, strategy order): {'skip_no_reclaim': 316, 'skip_stop_too_tight': 2755, 'skip_no_swing': 1}
- raw reclaim (pre-stop): 186 · all stop-tight=186 · fee-floor=0 · would_signal=0 · max reclaim stop 0.3850%
- fee-edge (RT_FEE_FLOOR 14bp / maker6+taker8): **0 skips**. 2.5R at min 0.4% stop = 100bp > 14bp — cannot kill a legal setup.
- fill_on_signal: **True** (`signal_15m_maker`). Synthetic reclaim emits OPEN.
- locked PASS remake last fill: **2026-07-07T05:10:00Z** (window through 2026-08-14). Fills inside Jul15–Aug15: **0**.
- root cause: 0-trade is the 0.4% min-stop gate, not a wiring or fee miss.
