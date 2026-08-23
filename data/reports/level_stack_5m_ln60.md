# Real-data paper harness report

- Generated: `2026-08-23T01:17:39.861068+00:00`
- Source(s): `{'BTCUSDT': 'binance_usdm'}`
- Symbols: `['BTCUSDT']`
- Days requested: `179.99998842592592` / span `193.9965`
- Live orders: **false** (paper only)

## Combined metrics

| Metric | Value |
|---|---|
| Equity | 1000.0 → 480.3335 |
| PnL | -519.6665 |
| Trades | 264 |
| Win rate | 0.4356 |
| Expectancy | -1.969 |
| Expectancy (2× fee stress) | -4.2664 |
| Sharpe stub | -2.8697 |
| Max DD | 571.3687 (0.54328) |
| Profit factor | 0.6406 |
| Fee drag % | 0.2035 |
| Fees total | 606.5093 |
| Funding paid net | -0.1438 |
| Trades/day | 1.4667 |
| First trade | 2026-02-16T19:35:00+00:00 |
| Last trade | 2026-08-14T11:45:00+00:00 |

## Pass / fail (does **not** unlock live)

**Result: FAIL**

- `closes_ge_100`: ok
- `sharpe_ge_1`: FAIL
- `max_dd_le_15pct`: FAIL
- `profit_factor_ge_1_3`: FAIL
- `expectancy_2x_fee_stress_gt_0`: FAIL

## Lean PASS / FAIL (does **not** unlock live)

**Result: FAIL**

- `net_plus`: FAIL
- `pf_ge_1_25`: FAIL
- `dd_le_20pct`: FAIL
- `trades_ge_20`: ok
- `top1_le_25pct`: ok
- `not_death_miracle`: ok
- top1_win_share: `0.0495`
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
  "timeline_bars": 55872,
  "symbols": [
    "BTCUSDT"
  ],
  "source": "binance_usdm",
  "per_symbol": {
    "BTCUSDT": {
      "source": "binance_usdm",
      "bars_5m": 55872,
      "span_days": 193.99652777777777,
      "oi_known": false,
      "oi_coverage": 0.0,
      "funding_coverage": 0.9294,
      "gap_bars_5m": 0,
      "funding_stamps": 540
    }
  },
  "oi_coverage": {
    "BTCUSDT": 0.0
  },
  "funding_coverage": {
    "BTCUSDT": 0.9294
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

- **BTCUSDT**: {'trade_count': 264, 'expectancy': -1.969, 'win_rate': 0.4356, 'sharpe_stub': -2.8697, 'pnl_total': -519.8103, 'fees_total': 606.5093}
