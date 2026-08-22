# Real-data paper harness report

- Generated: `2026-08-22T07:02:16.535508+00:00`
- Source(s): `{'BTCUSDT': 'okx_usdtm_swap_prefetch:okx', 'ETHUSDT': 'okx_usdtm_swap_prefetch:okx'}`
- Symbols: `['BTCUSDT', 'ETHUSDT']`
- Days requested: `90.0` / span `89.9757`
- Live orders: **false** (paper only)

## Combined metrics

| Metric | Value |
|---|---|
| Equity | 1000.0 → 806.2892 |
| PnL | -193.7108 |
| Trades | 131 |
| Win rate | 0.313 |
| Expectancy | -1.4772 |
| Expectancy (2× fee stress) | -3.3496 |
| Sharpe stub | -2.4027 |
| Max DD | 216.2869 (0.215573) |
| Profit factor | 0.6825 |
| Fee drag % | 0.193 |

## Pass / fail (does **not** unlock live)

**Result: FAIL**

- `closes_ge_100`: ok
- `sharpe_ge_1`: FAIL
- `max_dd_le_15pct`: FAIL
- `profit_factor_ge_1_3`: FAIL
- `expectancy_2x_fee_stress_gt_0`: FAIL

## Data quality

```json
{
  "timeline_bars": 25914,
  "symbols": [
    "BTCUSDT",
    "ETHUSDT"
  ],
  "source": "okx_usdtm_swap_prefetch:okx",
  "per_symbol": {
    "BTCUSDT": {
      "source": "okx_usdtm_swap_prefetch:okx",
      "bars_5m": 25914,
      "span_days": 89.97569444444444,
      "oi_known": false,
      "oi_coverage": 0.0,
      "funding_coverage": 1.0,
      "gap_bars_5m": 0,
      "funding_stamps": 270
    },
    "ETHUSDT": {
      "source": "okx_usdtm_swap_prefetch:okx",
      "bars_5m": 25914,
      "span_days": 89.97569444444444,
      "oi_known": false,
      "oi_coverage": 0.0,
      "funding_coverage": 1.0,
      "gap_bars_5m": 0,
      "funding_stamps": 270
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

- **BTCUSDT**: {'trade_count': 42, 'expectancy': -1.155, 'win_rate': 0.3571, 'sharpe_stub': -1.8301, 'pnl_total': -48.5119, 'fees_total': 79.0116}
- **ETHUSDT**: {'trade_count': 89, 'expectancy': -1.6292, 'win_rate': 0.2921, 'sharpe_stub': -2.6927, 'pnl_total': -144.9957, 'fees_total': 166.2826}
