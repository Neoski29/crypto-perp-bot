# H8b 15m MEXC API fee stress — paper harness (LIVE LOCKED)

Paper only. No live keys / orders. Knobs unchanged except fees.

**Window:** decision 2026-02-16 → 2026-08-14 UTC (data from 2026-02-14). Source: `binance_usdm` BTCUSDT. 52,416 5m bars, 0 gaps, funding coverage 0.9248 (504 stamps).

**THIS run fees:** maker 0.06% / taker 0.08% + 1 bp slip on taker/gap/stop. Stop exits force taker. Funding on.

**Original comparison fees:** maker 0.02% / taker 0.06% (same knobs / window / slip).

## Numbers

| | original 0.02/0.06 | MEXC API 0.06/0.08 |
|---|---|---|
| Equity | 1000.0 → 945.8558 | 1000.0 → 857.2145 |
| Trades | 30 | 30 |
| WR | 0.5333 | 0.5333 |
| PF | 0.804 | 0.4486 |
| Sharpe | -1.2163 | -4.983 |
| DD% | 10.6782 | 15.3936 |
| fees$ | 80.4094 | 119.2886 |
| funding$ | 0.1428 | 0.1186 |
| first | 2026-02-17T03:40:00Z | 2026-02-17T03:40:00Z |
| last | 2026-07-07T05:10:00Z | 2026-07-07T05:10:00Z |
| top1 | 0.2264 | 0.1942 |
| death-miracle | no | no |

MEXC API one-liner: `1000.0→857.2145 n=30 t/d=0.1648 WR=0.5333 PF=0.4486 Sharpe=-4.983 maxDD%=0.153936 fees$=119.2886 funding$=0.1186 first=2026-02-17T03:40:00Z last=2026-07-07T05:10:00Z lean=FAIL (net+, PF≥1.25) window≤Aug14=ok`

Original one-liner: `1000.0→945.8558 n=30 t/d=0.1648 WR=0.5333 PF=0.804 Sharpe=-1.2163 maxDD%=0.106782 fees$=80.4094 funding$=0.1428 first=2026-02-17T03:40:00Z last=2026-07-07T05:10:00Z lean=FAIL (net+, PF≥1.25) window≤Aug14=ok`

## Lean vs gates (does **not** unlock live)

MEXC API: **FAIL** — net+ FAIL, PF≥1.25 FAIL, DD≤20% ok, trades≥20 ok, top1≤25% ok, not death-miracle ok. checklist window≤Aug14 ok.

Original 0.02/0.06 (same window): **FAIL** — net+ FAIL, PF≥1.25 FAIL; other lean gates ok.

Same 30 fills (WR unchanged). Fee drag $80.41 → $119.29. Equity −$54.14 → −$142.79. DD 10.68% → 15.39% (still ≤20%).

## Verdict

API-fee stress FAIL vs original (both lean FAIL; MEXC API worse: extra −$88.64 equity, PF 0.80→0.45).
