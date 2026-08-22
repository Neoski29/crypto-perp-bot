# Real-data paper harness report

- Generated: `2026-08-22T07:19:41.796522+00:00`
- Source(s): `{'BTCUSDT': 'okx_usdtm_swap_prefetch:okx', 'ETHUSDT': 'okx_usdtm_swap_prefetch:okx'}`
- Symbols: `['BTCUSDT', 'ETHUSDT']`
- Days requested: `90.0` / span `89.9653`
- Live orders: **false** (paper only)

## Combined metrics

| Metric | Value |
|---|---|
| Equity | 1000.0 → 1164.3151 |
| PnL | 164.3151 |
| Trades | 20 |
| Win rate | 0.2 |
| Expectancy | 8.3103 |
| Expectancy (2× fee stress) | 6.7156 |
| Sharpe stub | 1.9765 |
| Max DD | 153.7069 (0.153707) |
| Profit factor | 1.6829 |
| Fee drag % | 0.0466 |

## Pass / fail (does **not** unlock live)

**Result: FAIL**

- `closes_ge_100`: FAIL
- `sharpe_ge_1`: ok
- `max_dd_le_15pct`: FAIL
- `profit_factor_ge_1_3`: ok
- `expectancy_2x_fee_stress_gt_0`: ok

## Data quality

```json
{
  "timeline_bars": 25911,
  "symbols": [
    "BTCUSDT",
    "ETHUSDT"
  ],
  "source": "okx_usdtm_swap_prefetch:okx",
  "per_symbol": {
    "BTCUSDT": {
      "source": "okx_usdtm_swap_prefetch:okx",
      "bars_5m": 25911,
      "span_days": 89.96527777777777,
      "oi_known": false,
      "oi_coverage": 0.0,
      "funding_coverage": 1.0,
      "gap_bars_5m": 0,
      "funding_stamps": 270
    },
    "ETHUSDT": {
      "source": "okx_usdtm_swap_prefetch:okx",
      "bars_5m": 25911,
      "span_days": 89.96527777777777,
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

- **BTCUSDT**: {'trade_count': 17, 'expectancy': -13.1168, 'win_rate': 0.0588, 'sharpe_stub': -18.8212, 'pnl_total': -222.9854, 'fees_total': 27.0175}
- **ETHUSDT**: {'trade_count': 3, 'expectancy': 129.7303, 'win_rate': 1.0, 'sharpe_stub': None, 'pnl_total': 389.191, 'fees_total': 4.8763}
