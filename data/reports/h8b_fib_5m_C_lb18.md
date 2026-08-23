# Real-data paper harness report

- Generated: `2026-08-23T01:02:26.169459+00:00`
- Source(s): `{'BTCUSDT': 'binance_usdm'}`
- Symbols: `['BTCUSDT']`
- Days requested: `179.99998842592592` / span `180.9965`
- Live orders: **false** (paper only)

## Combined metrics

| Metric | Value |
|---|---|
| Equity | 1000.0 → 988.012 |
| PnL | -11.988 |
| Trades | 2 |
| Win rate | 0.5 |
| Expectancy | -5.994 |
| Expectancy (2× fee stress) | -9.4189 |
| Sharpe stub | None |
| Max DD | 21.984 (0.021984) |
| Profit factor | 0.4331 |
| Fee drag % | 0.1844 |
| Fees total | 6.8498 |
| Funding paid net | 0.0 |
| Trades/day | 0.0111 |
| First trade | 2026-02-18T16:10:00+00:00 |
| Last trade | 2026-03-31T18:25:00+00:00 |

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
- top1_win_share: `1.0`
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

- **BTCUSDT**: {'trade_count': 2, 'expectancy': -5.994, 'win_rate': 0.5, 'sharpe_stub': None, 'pnl_total': -11.988, 'fees_total': 6.8498}
