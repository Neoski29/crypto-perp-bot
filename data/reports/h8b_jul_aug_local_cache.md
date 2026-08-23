# H8b Jul–Aug local-cache packets (LIVE LOCKED)

Same BTCUSDT cache · same window · min_stop **0.4% not loosened**.

## A) live tip 6/8 + undersize-to-fit @ $1076

```
H8b signal_15m_maker LOCAL CACHE PACKET A live 6/8 undersize @ $1076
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
  fees                  0.0006/0.0008
  size_mode             live_undersize
  data path             data/cache/BTCUSDT_5m_2026-07-10_2026-08-16.json
  bar count             10656
```

## B) frozen PASS 2/6 · no undersize · paper 2%

Locked remake path: `H8B_MAKER_FEE=0.0002` / `H8B_TAKER_FEE=0.0006`, `fill_on_signal=True`, size = 2% equity / (stop + 2× maker). No `evaluate_live_entry`, no margin cap, no $1000 live floor. Start equity **$1000** (PASS remake book).

```
H8b signal_15m_maker LOCAL CACHE PACKET B frozen 2/6 paper 2% no undersize
  n trades              0
  win rate              n/a
  net P&L $             0.0
  PF                    n/a
  max DD%               0.0
  avg profit/trade      n/a
  median                n/a
  best / worst          n/a / n/a
  undersized vs full 2% 0 / 0
  equity end            1000.0
  start equity used     1000.0
  fees                  0.0002/0.0006
  size_mode             pass_paper_2pct
  data path             data/cache/BTCUSDT_5m_2026-07-10_2026-08-16.json
  bar count             10656
```

## Skip histogram + root cause

- skip histogram (15m closes, strategy order): {'skip_no_reclaim': 316, 'skip_stop_too_tight': 2755, 'skip_no_swing': 1}
- raw reclaim (pre-stop): 186 · all stop-tight=186 · fee-floor=0 · would_signal=0 · max reclaim stop 0.3850%
- A vs B n_trades: 0 vs 0. Both A and B n=0. Not a fee/sizing delta. Reconciles to PASS last fill 2026-07-07T05:10Z.
- fill_on_signal: **True** (`signal_15m_maker`). min_stop 0.4% unchanged.
- locked PASS remake last fill: **2026-07-07T05:10:00Z**. Fills inside Jul15–Aug15: **0**.
- root cause: 0-trade is the 0.4% min-stop gate, not a 6/8 or undersize miss.
