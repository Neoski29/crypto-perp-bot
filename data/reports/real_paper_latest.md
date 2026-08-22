# Real-data paper harness report

- Generated: `2026-08-22T08:08:31.711622+00:00`
- Source(s): `{'BTCUSDT': 'okx_usdtm_swap_prefetch:okx', 'ETHUSDT': 'okx_usdtm_swap_prefetch:okx'}`
- Symbols: `['BTCUSDT', 'ETHUSDT']`
- Days requested: `90.0` / span `89.9306`
- Live orders: **false** (paper only)

## Combined metrics

| Metric | Value |
|---|---|
| Equity | 1000.0 → 476.6772 |
| PnL | -523.3228 |
| Trades | 101 |
| Win rate | 0.3168 |
| Expectancy | -5.1897 |
| Expectancy (2× fee stress) | -9.524 |
| Sharpe stub | -4.2823 |
| Max DD | 527.275 (0.527275) |
| Profit factor | 0.5833 |
| Fee drag % | 0.1802 |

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

- **BTCUSDT**: {'trade_count': 82, 'expectancy': -4.7084, 'win_rate': 0.3293, 'sharpe_stub': -3.6832, 'pnl_total': -386.0892, 'fees_total': 358.879}
- **ETHUSDT**: {'trade_count': 19, 'expectancy': -7.2668, 'win_rate': 0.2632, 'sharpe_stub': -5.5217, 'pnl_total': -138.0689, 'fees_total': 78.8913}
