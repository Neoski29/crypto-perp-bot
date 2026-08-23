# H8b 15m MEXC API tip (corrected engine, LIVE LOCKED)

- data_source: `binance_usdm`
- fee schedule: maker **0.06%** / taker **0.08%** tip
- fill_rule: `signal_15m_maker` (NOT later-5m re-touch)
- vs remake 0.02/0.06: 1000→1381.20 n=52 PF=2.2657 lean=PASS

# Real-data paper harness report

- Generated: `2026-08-23T01:50:30.396212+00:00`
- Source(s): `{'BTCUSDT': 'binance_usdm'}`
- Symbols: `['BTCUSDT']`
- Days requested: `179.99998842592592` / span `181.9965`
- Live orders: **false** (paper only)

## Combined metrics

| Metric | Value |
|---|---|
| Equity | 1000.0 → 1177.872 |
| PnL | 177.872 |
| Trades | 52 |
| Win rate | 0.6346 |
| Expectancy | 3.4116 |
| Expectancy (2× fee stress) | -1.3056 |
| Sharpe stub | 3.0818 |
| Max DD | 56.7012 (0.05104) |
| Profit factor | 1.6309 |
| Fee drag % | 0.249 |
| Fees total | 245.294 |
| Funding paid net | -0.4696 |
| Trades/day | 0.2857 |
| First trade | 2026-02-17T02:10:00+00:00 |
| Last trade | 2026-07-07T05:10:00+00:00 |

## Pass / fail (does **not** unlock live)

**Result: FAIL**

- `closes_ge_100`: FAIL
- `sharpe_ge_1`: ok
- `max_dd_le_15pct`: ok
- `profit_factor_ge_1_3`: ok
- `expectancy_2x_fee_stress_gt_0`: FAIL

## Lean PASS / FAIL (does **not** unlock live)

**Result: PASS**

- `net_plus`: ok
- `pf_ge_1_25`: ok
- `dd_le_20pct`: ok
- `trades_ge_20`: ok
- `top1_le_25pct`: ok
- `not_death_miracle`: ok
- top1_win_share: `0.101`
- death_miracle: `False`

## Checklist

- `window`: ok
- `window_le_aug14`: ok
- `fees`: ok
- `funding`: ok
- `no_lookahead`: ok
- `live_locked`: ok

## Data quality

```json
{
  "timeline_bars": 52416,
  "symbols": [
    "BTCUSDT"
  ],
  "source": "binance_usdm",
  "per_symbol": {
    "BTCUSDT": {
      "source": "binance_usdm",
      "bars_5m": 52416,
      "span_days": 181.99652777777777,
      "oi_known": false,
      "oi_coverage": 0.0,
      "funding_coverage": 0.9248,
      "gap_bars_5m": 0,
      "funding_stamps": 504
    }
  },
  "oi_coverage": {
    "BTCUSDT": 0.0
  },
  "funding_coverage": {
    "BTCUSDT": 0.9248
  },
  "gaps": {
    "BTCUSDT": 0
  },
  "oi_known": false,
  "notes": [
    "historical OI often unavailable on public REST \u2014 oi_known=false",
    "data_source=binance_usdm"
  ]
}
```

## Per symbol

- **BTCUSDT**: {'trade_count': 52, 'expectancy': 3.4116, 'win_rate': 0.6346, 'sharpe_stub': 3.0818, 'pnl_total': 177.4024, 'fees_total': 245.294}
