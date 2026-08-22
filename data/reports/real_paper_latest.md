# Real-data paper harness report

- Generated: `2026-08-22T07:10:07.411814+00:00`
- Source(s): `{'BTCUSDT': 'okx_usdtm_swap_prefetch:okx', 'ETHUSDT': 'okx_usdtm_swap_prefetch:okx'}`
- Symbols: `['BTCUSDT', 'ETHUSDT']`
- Days requested: `90.0` / span `89.9722`
- Live orders: **false** (paper only)

## Combined metrics

| Metric | Value |
|---|---|
| Equity | 1000.0 → 1264.7623 |
| PnL | 264.7623 |
| Trades | 19 |
| Win rate | 0.2632 |
| Expectancy | 14.0457 |
| Expectancy (2× fee stress) | 12.2106 |
| Sharpe stub | 2.806 |
| Max DD | 192.0977 (0.170286) |
| Profit factor | 1.9386 |
| Fee drag % | 0.0401 |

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
  "timeline_bars": 25913,
  "symbols": [
    "BTCUSDT",
    "ETHUSDT"
  ],
  "source": "okx_usdtm_swap_prefetch:okx",
  "per_symbol": {
    "BTCUSDT": {
      "source": "okx_usdtm_swap_prefetch:okx",
      "bars_5m": 25913,
      "span_days": 89.97222222222223,
      "oi_known": false,
      "oi_coverage": 0.0,
      "funding_coverage": 1.0,
      "gap_bars_5m": 0,
      "funding_stamps": 270
    },
    "ETHUSDT": {
      "source": "okx_usdtm_swap_prefetch:okx",
      "bars_5m": 25913,
      "span_days": 89.97222222222223,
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

- **BTCUSDT**: {'trade_count': 12, 'expectancy': -0.1969, 'win_rate': 0.25, 'sharpe_stub': 0.2078, 'pnl_total': -2.3633, 'fees_total': 21.914}
- **ETHUSDT**: {'trade_count': 7, 'expectancy': 38.4617, 'win_rate': 0.2857, 'sharpe_stub': 4.7533, 'pnl_total': 269.2316, 'fees_total': 12.9531}
