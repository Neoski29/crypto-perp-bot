# Real-data paper harness report

- Generated: `2026-08-22T06:39:55.332154+00:00`
- Source(s): `{'BTCUSDT': 'mexc_contract', 'ETHUSDT': 'mexc_contract'}`
- Symbols: `['BTCUSDT', 'ETHUSDT']`
- Days requested: `90.0` / span `89.9965`
- Live orders: **false** (paper only)

## Combined metrics

| Metric | Value |
|---|---|
| Equity | 1000.0 → 902.8469 |
| PnL | -97.1531 |
| Trades | 18 |
| Win rate | 0.3333 |
| Expectancy | -5.3974 |
| Expectancy (2× fee stress) | -9.2198 |
| Sharpe stub | -9.2231 |
| Max DD | 98.7934 (0.098632) |
| Profit factor | 0.2456 |
| Fee drag % | 0.3002 |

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
  "timeline_bars": 25920,
  "symbols": [
    "BTCUSDT",
    "ETHUSDT"
  ],
  "source": "mexc_contract",
  "per_symbol": {
    "BTCUSDT": {
      "source": "mexc_contract",
      "bars_5m": 25920,
      "span_days": 89.99652777777777,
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
    "data_source=mexc_contract"
  ]
}
```

## Per symbol

- **BTCUSDT**: {'trade_count': 11, 'expectancy': -4.1629, 'win_rate': 0.4545, 'sharpe_stub': -6.6205, 'pnl_total': -45.7917, 'fees_total': 41.6378}
- **ETHUSDT**: {'trade_count': 7, 'expectancy': -7.3373, 'win_rate': 0.1429, 'sharpe_stub': -13.8259, 'pnl_total': -51.3614, 'fees_total': 27.1659}
