# Real-data paper harness report

- Generated: `2026-08-22T08:10:49.337821+00:00`
- Source(s): `{'BTCUSDT': 'okx_usdtm_swap_prefetch:okx', 'ETHUSDT': 'okx_usdtm_swap_prefetch:okx'}`
- Symbols: `['BTCUSDT', 'ETHUSDT']`
- Days requested: `90.0` / span `89.9306`
- Live orders: **false** (paper only)

## Combined metrics

| Metric | Value |
|---|---|
| Equity | 1000.0 → 299.3383 |
| PnL | -700.6617 |
| Trades | 159 |
| Win rate | 0.1195 |
| Expectancy | -4.407 |
| Expectancy (2× fee stress) | -8.1925 |
| Sharpe stub | -9.6939 |
| Max DD | 708.7306 (0.708731) |
| Profit factor | 0.2247 |
| Fee drag % | 0.3522 |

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

- **BTCUSDT**: {'trade_count': 101, 'expectancy': -4.2722, 'win_rate': 0.1485, 'sharpe_stub': -9.1434, 'pnl_total': -431.493, 'fees_total': 395.2958}
- **ETHUSDT**: {'trade_count': 58, 'expectancy': -4.6418, 'win_rate': 0.069, 'sharpe_stub': -10.9176, 'pnl_total': -269.2223, 'fees_total': 206.5989}
