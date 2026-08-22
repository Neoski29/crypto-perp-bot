# Real-data paper harness report

- Generated: `2026-08-22T07:33:52.557874+00:00`
- Source(s): `{'BTCUSDT': 'okx_usdtm_swap_proxy', 'ETHUSDT': 'okx_usdtm_swap_proxy', 'SOLUSDT': 'okx_usdtm_swap_proxy'}`
- Symbols: `['BTCUSDT', 'ETHUSDT', 'SOLUSDT']`
- Days requested: `365.0` / span `364.9965`
- Live orders: **false** (paper only)

## Combined metrics

| Metric | Value |
|---|---|
| Equity | 1000.0 → 898.0195 |
| PnL | -101.9805 |
| Trades | 98 |
| Win rate | 0.2041 |
| Expectancy | -1.0462 |
| Expectancy (2× fee stress) | -2.6805 |
| Sharpe stub | 0.1594 |
| Max DD | 601.0414 (0.481514) |
| Profit factor | 0.9361 |
| Fee drag % | 0.0491 |

## Pass / fail (does **not** unlock live)

**Result: FAIL**

- `closes_ge_100`: FAIL
- `sharpe_ge_1`: FAIL
- `max_dd_le_15pct`: FAIL
- `profit_factor_ge_1_3`: FAIL
- `expectancy_2x_fee_stress_gt_0`: FAIL

## Data quality

```json
{
  "timeline_bars": 105120,
  "symbols": [
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT"
  ],
  "source": "okx_usdtm_swap_proxy",
  "per_symbol": {
    "BTCUSDT": {
      "source": "okx_usdtm_swap_proxy",
      "bars_5m": 105120,
      "span_days": 364.99652777777777,
      "oi_known": false,
      "oi_coverage": 0.0,
      "funding_coverage": 0.2633,
      "gap_bars_5m": 0,
      "funding_stamps": 288
    },
    "ETHUSDT": {
      "source": "okx_usdtm_swap_proxy",
      "bars_5m": 105120,
      "span_days": 364.99652777777777,
      "oi_known": false,
      "oi_coverage": 0.0,
      "funding_coverage": 0.2633,
      "gap_bars_5m": 0,
      "funding_stamps": 288
    },
    "SOLUSDT": {
      "source": "okx_usdtm_swap_proxy",
      "bars_5m": 105120,
      "span_days": 364.99652777777777,
      "oi_known": false,
      "oi_coverage": 0.0,
      "funding_coverage": 0.2633,
      "gap_bars_5m": 0,
      "funding_stamps": 288
    }
  },
  "oi_coverage": {
    "BTCUSDT": 0.0,
    "ETHUSDT": 0.0,
    "SOLUSDT": 0.0
  },
  "funding_coverage": {
    "BTCUSDT": 0.2633,
    "ETHUSDT": 0.2633,
    "SOLUSDT": 0.2633
  },
  "gaps": {
    "BTCUSDT": 0,
    "ETHUSDT": 0,
    "SOLUSDT": 0
  },
  "oi_known": false,
  "notes": [
    "historical OI often unavailable on public REST \u2014 oi_known=false",
    "data_source=okx_usdtm_swap_proxy"
  ]
}
```

## Per symbol

- **BTCUSDT**: {'trade_count': 57, 'expectancy': -1.2472, 'win_rate': 0.2105, 'sharpe_stub': 0.0822, 'pnl_total': -71.0931, 'fees_total': 94.6569}
- **SOLUSDT**: {'trade_count': 19, 'expectancy': 1.3947, 'win_rate': 0.2632, 'sharpe_stub': 0.823, 'pnl_total': 26.4987, 'fees_total': 30.7975}
- **ETHUSDT**: {'trade_count': 22, 'expectancy': -2.6335, 'win_rate': 0.1364, 'sharpe_stub': -0.1269, 'pnl_total': -57.9369, 'fees_total': 34.6999}
