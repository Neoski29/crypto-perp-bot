# H8b 15m locked PASS remake (LIVE LOCKED)

- data_source: `binance_usdm`
- fee schedule: maker 0.02% / taker 0.06%
- fill_rule: `signal_15m_maker`
- remake: 1000.0→1381.1999 n=52 WR=0.6923 PF=2.2657 Sharpe=5.1119 maxDD%=0.047134 fees$=172.8371 funding$=-0.5653 first=2026-02-17T02:10:00+00:00 last=2026-07-07T05:10:00+00:00 bars=51840 fill=signal_15m_maker data_source={'BTCUSDT': 'binance_usdm'} fees=0.0002/0.0006 lean=PASS
- locked target: 50tr $1269 PF1.68 fee$160

## Fee endpoints (report only, does not unlock live)

- maker0/taker0.01: 1000.0→1589.928 n=52 WR=0.6731 PF=2.6542 Sharpe=6.1472 maxDD%=0.072268 fees$=24.8814 funding$=-0.6447 first=2026-02-17T02:10:00+00:00 last=2026-07-07T05:10:00+00:00 bars=51840 fill=signal_15m_maker data_source={'BTCUSDT': 'binance_usdm'} fees=0.0/0.0001 lean=PASS
- maker0/taker0.08: 1000.0→1390.2497 n=52 WR=0.6923 PF=2.1878 Sharpe=4.9255 maxDD%=0.048716 fees$=189.5591 funding$=-0.6173 first=2026-02-17T02:10:00+00:00 last=2026-07-07T05:10:00+00:00 bars=51840 fill=signal_15m_maker data_source={'BTCUSDT': 'binance_usdm'} fees=0.0/0.0008 lean=PASS

```json
{
  "passed": true,
  "unlocks_live": false,
  "checks": {
    "net_plus": true,
    "pf_ge_1_25": true,
    "dd_le_20pct": true,
    "trades_ge_20": true,
    "top1_le_25pct": true,
    "not_death_miracle": true
  },
  "top1_win_share": 0.092,
  "death_miracle": false,
  "thresholds": {
    "min_trades": 20,
    "min_profit_factor": 1.25,
    "max_dd_pct": 0.2,
    "max_top1_win_share": 0.25,
    "net_plus": true,
    "death_miracle": false
  },
  "note": "Lean PASS/FAIL does NOT unlock live trading."
}
```
