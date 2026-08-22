# Real-data paper harness report

- Generated: `2026-08-22T07:03:15.568605+00:00`
- Source(s): `{'BTCUSDT': 'okx_usdtm_swap_prefetch:okx', 'ETHUSDT': 'okx_usdtm_swap_prefetch:okx'}`
- Symbols: `['BTCUSDT', 'ETHUSDT']`
- Days requested: `90.0` / span `89.9757`
- Live orders: **false** (paper only)

## Combined metrics

| Metric | Value |
|---|---|
| Equity | 1000.0 → 266.6206 |
| PnL | -733.3794 |
| Trades | 212 |
| Win rate | 0.25 |
| Expectancy | -3.4579 |
| Expectancy (2× fee stress) | -7.3576 |
| Sharpe stub | -10.4679 |
| Max DD | 743.1897 (0.739159) |
| Profit factor | 0.2109 |
| Fee drag % | 0.4236 |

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

- **BTCETH_SPREAD**: {'trade_count': 212, 'expectancy': -3.4579, 'win_rate': 0.25, 'sharpe_stub': -10.4679, 'pnl_total': -733.0797, 'fees_total': 826.7278}
