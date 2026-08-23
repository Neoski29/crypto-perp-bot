# Real-data paper harness report

- Generated: `2026-08-23T01:02:23.761810+00:00`
- Source(s): `{'BTCUSDT': 'binance_usdm'}`
- Symbols: `['BTCUSDT']`
- Days requested: `179.99998842592592` / span `180.9965`
- Live orders: **false** (paper only)

## Combined metrics

| Metric | Value |
|---|---|
| Equity | 1000.0 → 1007.0238 |
| PnL | 7.0238 |
| Trades | 2 |
| Win rate | 0.5 |
| Expectancy | 3.5119 |
| Expectancy (2× fee stress) | 0.0491 |
| Sharpe stub | None |
| Max DD | 15.5196 (0.015177) |
| Profit factor | 1.4526 |
| Fee drag % | 0.1539 |
| Fees total | 6.9256 |
| Funding paid net | 0.0 |
| Trades/day | 0.0111 |
| First trade | 2026-03-11T14:00:00+00:00 |
| Last trade | 2026-06-26T13:45:00+00:00 |

## Pass / fail (does **not** unlock live)

**Result: FAIL**

- `closes_ge_100`: FAIL
- `sharpe_ge_1`: FAIL
- `max_dd_le_15pct`: ok
- `profit_factor_ge_1_3`: ok
- `expectancy_2x_fee_stress_gt_0`: ok

## Lean PASS / FAIL (does **not** unlock live)

**Result: FAIL**

- `net_plus`: ok
- `pf_ge_1_25`: ok
- `dd_le_20pct`: ok
- `trades_ge_20`: FAIL
- `top1_le_25pct`: FAIL
- `not_death_miracle`: FAIL
- top1_win_share: `1.0`
- death_miracle: `True`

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
  "timeline_bars": 52128,
  "symbols": [
    "BTCUSDT"
  ],
  "source": "binance_usdm",
  "per_symbol": {
    "BTCUSDT": {
      "source": "binance_usdm",
      "bars_5m": 52128,
      "span_days": 180.99652777777777,
      "oi_known": false,
      "oi_coverage": 0.0,
      "funding_coverage": 0.9244,
      "gap_bars_5m": 0,
      "funding_stamps": 501
    }
  },
  "oi_coverage": {
    "BTCUSDT": 0.0
  },
  "funding_coverage": {
    "BTCUSDT": 0.9244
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

- **BTCUSDT**: {'trade_count': 2, 'expectancy': 3.5119, 'win_rate': 0.5, 'sharpe_stub': None, 'pnl_total': 7.0238, 'fees_total': 6.9256}
