# Real-data paper harness report

- Generated: `2026-08-22T07:58:57.498981+00:00`
- Source(s): `{'BTCUSDT': 'okx_usdtm_swap_prefetch:okx', 'ETHUSDT': 'okx_usdtm_swap_prefetch:okx'}`
- Symbols: `['BTCUSDT', 'ETHUSDT']`
- Days requested: `90.0` / span `89.9375`
- Live orders: **false** (paper only)

## Combined metrics

| Metric | Value |
|---|---|
| Equity | 1000.0 → 475.1073 |
| PnL | -524.8927 |
| Trades | 156 |
| Win rate | 0.3013 |
| Expectancy | -3.3714 |
| Expectancy (2× fee stress) | -8.2129 |
| Sharpe stub | -2.844 |
| Max DD | 813.9165 (0.636278) |
| Profit factor | 0.7055 |
| Fee drag % | 0.1987 |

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
  "timeline_bars": 25903,
  "symbols": [
    "BTCUSDT",
    "ETHUSDT"
  ],
  "source": "okx_usdtm_swap_prefetch:okx",
  "per_symbol": {
    "BTCUSDT": {
      "source": "okx_usdtm_swap_prefetch:okx",
      "bars_5m": 25903,
      "span_days": 89.9375,
      "oi_known": false,
      "oi_coverage": 0.0,
      "funding_coverage": 1.0,
      "gap_bars_5m": 0,
      "funding_stamps": 270
    },
    "ETHUSDT": {
      "source": "okx_usdtm_swap_prefetch:okx",
      "bars_5m": 25903,
      "span_days": 89.9375,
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

- **ETHUSDT**: {'trade_count': 112, 'expectancy': -3.3395, 'win_rate': 0.3036, 'sharpe_stub': -2.4276, 'pnl_total': -374.0211, 'fees_total': 535.5213}
- **BTCUSDT**: {'trade_count': 44, 'expectancy': -3.4527, 'win_rate': 0.2955, 'sharpe_stub': -2.6614, 'pnl_total': -151.9197, 'fees_total': 219.7568}
