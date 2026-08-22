# Real-data paper harness report

- Generated: `2026-08-22T08:09:00.030614+00:00`
- Source(s): `{'BTCUSDT': 'okx_usdtm_swap_prefetch:okx', 'ETHUSDT': 'okx_usdtm_swap_prefetch:okx'}`
- Symbols: `['BTCUSDT', 'ETHUSDT']`
- Days requested: `90.0` / span `89.9306`
- Live orders: **false** (paper only)

## Combined metrics

| Metric | Value |
|---|---|
| Equity | 1000.0 → 903.7284 |
| PnL | -96.2716 |
| Trades | 12 |
| Win rate | 0.0833 |
| Expectancy | -7.9479 |
| Expectancy (2× fee stress) | -8.9611 |
| Sharpe stub | -8.8832 |
| Max DD | 128.6979 (0.128698) |
| Profit factor | 0.2508 |
| Fee drag % | 0.0709 |

## Pass / fail (does **not** unlock live)

**Result: FAIL**

- `closes_ge_100`: FAIL
- `sharpe_ge_1`: FAIL
- `max_dd_le_15pct`: ok
- `profit_factor_ge_1_3`: FAIL
- `expectancy_2x_fee_stress_gt_0`: FAIL

## Data quality

```json
{
  "timeline_bars": 25901,
  "symbols": [
    "BTCUSDT",
    "ETHUSDT"
  ],
  "source": "okx_usdtm_swap_prefetch:okx",
  "per_symbol": {
    "BTCUSDT": {
      "source": "okx_usdtm_swap_prefetch:okx",
      "bars_5m": 25901,
      "span_days": 89.93055555555556,
      "oi_known": false,
      "oi_coverage": 0.0,
      "funding_coverage": 1.0,
      "gap_bars_5m": 0,
      "funding_stamps": 269
    },
    "ETHUSDT": {
      "source": "okx_usdtm_swap_prefetch:okx",
      "bars_5m": 25901,
      "span_days": 89.93055555555556,
      "oi_known": false,
      "oi_coverage": 0.0,
      "funding_coverage": 1.0,
      "gap_bars_5m": 0,
      "funding_stamps": 269
    }
  },
  "oi_coverage": {
    "BTCUSDT": 0.0,
    "ETHUSDT": 0.0
  },
  "funding_coverage": {
    "BTCUSDT": 1.0,
    "ETHUSDT": 1.0
  },
  "gaps": {
    "BTCUSDT": 0,
    "ETHUSDT": 0
  },
  "oi_known": false,
  "notes": [
    "historical OI often unavailable on public REST \u2014 oi_known=false",
    "data_source=okx_usdtm_swap_prefetch:okx"
  ]
}
```

## Per symbol

- **BTCUSDT**: {'trade_count': 10, 'expectancy': -11.6109, 'win_rate': 0.0, 'sharpe_stub': -43.47, 'pnl_total': -116.109, 'fees_total': 10.1441}
- **ETHUSDT**: {'trade_count': 2, 'expectancy': 10.3674, 'win_rate': 0.5, 'sharpe_stub': None, 'pnl_total': 20.7347, 'fees_total': 2.015}
