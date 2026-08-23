# Real-data paper harness report

- Generated: `2026-08-23T01:45:15.887113+00:00`
- Source(s): `{'BTCUSDT': 'binance_usdm'}`
- Symbols: `['BTCUSDT']`
- Days requested: `179.99998842592592` / span `181.9965`
- Live orders: **false** (paper only)

## Combined metrics

| Metric | Value |
|---|---|
| Equity | 1000.0 → 1589.928 |
| PnL | 589.928 |
| Trades | 52 |
| Win rate | 0.6731 |
| Expectancy | 11.3324 |
| Expectancy (2× fee stress) | 10.8539 |
| Sharpe stub | 6.1472 |
| Max DD | 87.9147 (0.072268) |
| Profit factor | 2.6542 |
| Fee drag % | 0.0188 |
| Fees total | 24.8814 |
| Funding paid net | -0.6447 |
| Trades/day | 0.2857 |
| First trade | 2026-02-17T02:10:00+00:00 |
| Last trade | 2026-07-07T05:10:00+00:00 |

## Pass / fail (does **not** unlock live)

**Result: FAIL**

- `closes_ge_100`: FAIL
- `sharpe_ge_1`: ok
- `max_dd_le_15pct`: ok
- `profit_factor_ge_1_3`: ok
- `expectancy_2x_fee_stress_gt_0`: ok

## Lean PASS / FAIL (does **not** unlock live)

**Result: PASS**

- `net_plus`: ok
- `pf_ge_1_25`: ok
- `dd_le_20pct`: ok
- `trades_ge_20`: ok
- `top1_le_25pct`: ok
- `not_death_miracle`: ok
- top1_win_share: `0.0835`
- death_miracle: `False`

## Checklist

- `window`: ok
- `window_le_aug14`: ok
- `fees`: ok
- `funding`: ok
- `no_lookahead`: ok
- `live_locked`: ok

## Data quality

```json
{
  "timeline_bars": 52416,
  "symbols": [
    "BTCUSDT"
  ],
  "source": "binance_usdm",
  "per_symbol": {
    "BTCUSDT": {
      "source": "binance_usdm",
      "bars_5m": 52416,
      "span_days": 181.99652777777777,
      "oi_known": false,
      "oi_coverage": 0.0,
      "funding_coverage": 0.9248,
      "gap_bars_5m": 0,
      "funding_stamps": 504
    }
  },
  "oi_coverage": {
    "BTCUSDT": 0.0
  },
  "funding_coverage": {
    "BTCUSDT": 0.9248
  },
  "gaps": {
    "BTCUSDT": 0
  },
  "oi_known": false,
  "notes": [
    "historical OI often unavailable on public REST \u2014 oi_known=false",
    "data_source=binance_usdm"
  ]
}
```

## Per symbol

- **BTCUSDT**: {'trade_count': 52, 'expectancy': 11.3324, 'win_rate': 0.6731, 'sharpe_stub': 6.1472, 'pnl_total': 589.2833, 'fees_total': 24.8814}
