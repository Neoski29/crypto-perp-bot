# Real-data paper harness report

- Generated: `2026-08-22T06:35:47.179253+00:00`
- Source(s): `{'BTCUSDT': 'okx_usdtm_swap_prefetch:okx', 'ETHUSDT': 'mexc_contract'}`
- Symbols: `['BTCUSDT', 'ETHUSDT']`
- Days requested: `90.0` / span `89.9965`
- Live orders: **false** (paper only)

## Combined metrics

| Metric | Value |
|---|---|
| Equity | 1000.0 → 926.3334 |
| PnL | -73.6666 |
| Trades | 8 |
| Win rate | 0.125 |
| Expectancy | -9.2083 |
| Expectancy (2× fee stress) | -13.1669 |
| Sharpe stub | -16.0899 |
| Max DD | 73.6666 (0.073667) |
| Profit factor | 0.1149 |
| Fee drag % | 0.2544 |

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
  "source": "mexc_contract,okx_usdtm_swap_prefetch:okx",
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
      "source": "mexc_contract",
      "bars_5m": 25920,
      "span_days": 89.99652777777777,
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
    "data_source=mexc_contract,okx_usdtm_swap_prefetch:okx"
  ]
}
```

## Per symbol

- **ETHUSDT**: {'trade_count': 4, 'expectancy': -10.875, 'win_rate': 0.0, 'sharpe_stub': None, 'pnl_total': -43.5001, 'fees_total': 16.911}
- **BTCUSDT**: {'trade_count': 4, 'expectancy': -7.5416, 'win_rate': 0.25, 'sharpe_stub': None, 'pnl_total': -30.1665, 'fees_total': 14.7574}
