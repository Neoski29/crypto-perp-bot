# Real-data paper harness report

- Generated: `2026-08-22T06:37:07.702873+00:00`
- Source(s): `{'BTCUSDT': 'okx_usdtm_swap_prefetch:okx', 'ETHUSDT': 'okx_usdtm_swap_prefetch:okx'}`
- Symbols: `['BTCUSDT', 'ETHUSDT']`
- Days requested: `90.0` / span `89.9931`
- Live orders: **false** (paper only)

## Combined metrics

| Metric | Value |
|---|---|
| Equity | 1000.0 → 921.8796 |
| PnL | -78.1204 |
| Trades | 9 |
| Win rate | 0.1111 |
| Expectancy | -8.68 |
| Expectancy (2× fee stress) | -12.6913 |
| Sharpe stub | -17.4753 |
| Max DD | 78.1204 (0.07812) |
| Profit factor | 0.1088 |
| Fee drag % | 0.2708 |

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
  "timeline_bars": 25919,
  "symbols": [
    "BTCUSDT",
    "ETHUSDT"
  ],
  "source": "okx_usdtm_swap_prefetch:okx",
  "per_symbol": {
    "BTCUSDT": {
      "source": "okx_usdtm_swap_prefetch:okx",
      "bars_5m": 25919,
      "span_days": 89.99305555555556,
      "oi_known": false,
      "oi_coverage": 0.0,
      "funding_coverage": 1.0,
      "gap_bars_5m": 0,
      "funding_stamps": 270
    },
    "ETHUSDT": {
      "source": "okx_usdtm_swap_prefetch:okx",
      "bars_5m": 25919,
      "span_days": 89.99305555555556,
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

- **ETHUSDT**: {'trade_count': 6, 'expectancy': -9.9342, 'win_rate': 0.0, 'sharpe_stub': -33.9113, 'pnl_total': -59.6052, 'fees_total': 24.9677}
- **BTCUSDT**: {'trade_count': 3, 'expectancy': -6.1718, 'win_rate': 0.3333, 'sharpe_stub': None, 'pnl_total': -18.5153, 'fees_total': 11.1332}
