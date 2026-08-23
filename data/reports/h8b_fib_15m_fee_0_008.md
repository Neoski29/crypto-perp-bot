# Real-data paper harness report

- Generated: `2026-08-23T01:45:22.567590+00:00`
- Source(s): `{'BTCUSDT': 'binance_usdm'}`
- Symbols: `['BTCUSDT']`
- Days requested: `179.99998842592592` / span `181.9965`
- Live orders: **false** (paper only)

## Combined metrics

| Metric | Value |
|---|---|
| Equity | 1000.0 → 1390.2497 |
| PnL | 390.2497 |
| Trades | 52 |
| Win rate | 0.6923 |
| Expectancy | 7.4929 |
| Expectancy (2× fee stress) | 3.8476 |
| Sharpe stub | 4.9255 |
| Max DD | 60.2923 (0.048716) |
| Profit factor | 2.1878 |
| Fee drag % | 0.1535 |
| Fees total | 189.5591 |
| Funding paid net | -0.6173 |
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
- top1_win_share: `0.0979`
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

- **BTCUSDT**: {'trade_count': 52, 'expectancy': 7.4929, 'win_rate': 0.6923, 'sharpe_stub': 4.9255, 'pnl_total': 389.6324, 'fees_total': 189.5591}
