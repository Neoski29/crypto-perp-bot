# Real-data paper harness report

- Generated: `2026-08-22T06:59:31.111085+00:00`
- Source(s): `{'BTCUSDT': 'okx_usdtm_swap_prefetch:okx', 'ETHUSDT': 'okx_usdtm_swap_prefetch:okx'}`
- Symbols: `['BTCUSDT', 'ETHUSDT']`
- Days requested: `90.0` / span `89.9792`
- Live orders: **false** (paper only)

## Combined metrics

| Metric | Value |
|---|---|
| Equity | 1000.0 → 270.8288 |
| PnL | -729.1712 |
| Trades | 209 |
| Win rate | 0.2632 |
| Expectancy | -3.4879 |
| Expectancy (2× fee stress) | -7.4417 |
| Sharpe stub | -10.4312 |
| Max DD | 739.0503 (0.735042) |
| Profit factor | 0.2127 |
| Fee drag % | 0.424 |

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
  "timeline_bars": 25915,
  "symbols": [
    "BTCUSDT",
    "ETHUSDT"
  ],
  "source": "okx_usdtm_swap_prefetch:okx",
  "per_symbol": {
    "BTCUSDT": {
      "source": "okx_usdtm_swap_prefetch:okx",
      "bars_5m": 25915,
      "span_days": 89.97916666666667,
      "oi_known": false,
      "oi_coverage": 0.0,
      "funding_coverage": 1.0,
      "gap_bars_5m": 0,
      "funding_stamps": 270
    },
    "ETHUSDT": {
      "source": "okx_usdtm_swap_prefetch:okx",
      "bars_5m": 25915,
      "span_days": 89.97916666666667,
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

- **BTCETH_SPREAD**: {'trade_count': 209, 'expectancy': -3.4879, 'win_rate': 0.2632, 'sharpe_stub': -10.4312, 'pnl_total': -728.9691, 'fees_total': 826.3409}
