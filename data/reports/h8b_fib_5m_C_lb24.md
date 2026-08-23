# Real-data paper harness report

- Generated: `2026-08-23T01:02:28.680290+00:00`
- Source(s): `{'BTCUSDT': 'binance_usdm'}`
- Symbols: `['BTCUSDT']`
- Days requested: `179.99998842592592` / span `180.9965`
- Live orders: **false** (paper only)

## Combined metrics

| Metric | Value |
|---|---|
| Equity | 1000.0 → 954.7711 |
| PnL | -45.2289 |
| Trades | 7 |
| Win rate | 0.4286 |
| Expectancy | -6.4652 |
| Expectancy (2× fee stress) | -9.8621 |
| Sharpe stub | -3.4032 |
| Max DD | 63.6514 (0.0625) |
| Profit factor | 0.5863 |
| Fee drag % | 0.1205 |
| Fees total | 23.7784 |
| Funding paid net | -0.0276 |
| Trades/day | 0.0389 |
| First trade | 2026-02-17T16:35:00+00:00 |
| Last trade | 2026-06-05T20:05:00+00:00 |

## Pass / fail (does **not** unlock live)

**Result: FAIL**

- `closes_ge_100`: FAIL
- `sharpe_ge_1`: FAIL
- `max_dd_le_15pct`: ok
- `profit_factor_ge_1_3`: FAIL
- `expectancy_2x_fee_stress_gt_0`: FAIL

## Lean PASS / FAIL (does **not** unlock live)

**Result: FAIL**

- `net_plus`: FAIL
- `pf_ge_1_25`: FAIL
- `dd_le_20pct`: ok
- `trades_ge_20`: FAIL
- `top1_le_25pct`: FAIL
- `not_death_miracle`: ok
- top1_win_share: `0.5675`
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
  "timeline_bars": 52128,
  "symbols": [
    "BTCUSDT"
  ],
  "source": "binance_usdm",
  "per_symbol": {
    "BTCUSDT": {
      "source": "binance_usdm",
      "bars_5m": 52128,
      "span_days": 180.99652777777777,
      "oi_known": false,
      "oi_coverage": 0.0,
      "funding_coverage": 0.9244,
      "gap_bars_5m": 0,
      "funding_stamps": 501
    }
  },
  "oi_coverage": {
    "BTCUSDT": 0.0
  },
  "funding_coverage": {
    "BTCUSDT": 0.9244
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

- **BTCUSDT**: {'trade_count': 7, 'expectancy': -6.4652, 'win_rate': 0.4286, 'sharpe_stub': -3.4032, 'pnl_total': -45.2566, 'fees_total': 23.7784}
