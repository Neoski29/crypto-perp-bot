# H8b 15m locked PASS remake (LIVE LOCKED)

- data_source: `binance_usdm`
- fee schedule: maker **0.02%** / taker **0.06%**
- fill_rule: `signal_15m_maker` (reclaim 15m already tagged fib618)
- window: decision 2026-02-16 → 2026-08-14 · bars_run 51840 · 0 gaps
- live orders: **false**

## Numbers

| | locked PASS | remake (this engine) | broken later-bar remake |
|---|---|---|---|
| Equity | 1000 → 1269.55 | 1000.0 → 1381.1999 | 1000.0 → 945.8558 |
| Trades | 50 | 52 | 30 |
| PF | 1.68 | 2.2657 | 0.804 |
| DD% | 10.7 | 4.7134 | 10.6782 |
| fees$ | 160 | 172.8371 | 80.4094 |
| WR | — | 0.6923 | 0.5333 |
| Sharpe | — | 5.1119 | -1.2163 |
| first / last | — | 2026-02-17T02:10Z / 2026-07-07T05:10Z | 2026-02-17T03:40Z / 2026-07-07T05:10Z |
| lean | PASS | PASS | FAIL |

One-liner: `1000.0→1381.1999 n=52 WR=0.6923 PF=2.2657 Sharpe=5.1119 maxDD%=4.7134 fees$=172.84 funding$=-0.57 first=2026-02-17T02:10Z last=2026-07-07T05:10Z bars=51840 fill=signal_15m_maker data_source=binance_usdm fees=0.0002/0.0006 lean=PASS`

## Fee endpoints (corrected engine — report only, does not unlock live)

- data_source `binance_usdm` · maker 0% / taker 0.01%: `1000.0→1589.928 n=52 WR=0.6731 PF=2.6542 Sharpe=6.1472 maxDD%=7.2268 fees$=24.88 funding$=-0.64 lean=PASS`
- data_source `binance_usdm` · maker 0% / taker 0.08%: `1000.0→1390.2497 n=52 WR=0.6923 PF=2.1878 Sharpe=4.9255 maxDD%=4.8716 fees$=189.56 funding$=-0.62 lean=PASS`

## RCA

`scripts/run_h8b_fib_15m.py` on this branch was a **dashboard launcher**, not the locked PASS harness. The fee-stress remake used **later-5m re-touch** (`fill_on_signal=False`): 52 signals, only 30 re-touched, 22 cancelled (day roll / 90m / fib786). That 30-trade book is a different engine, so API 0.06/0.08 was not a pure fee stress.

Corrected fill_rule `signal_15m_maker` (PASS path: emit maker @ fib618 on the reclaim 15m; matcher fills limit without requiring that last 5m to re-tag) restores **52 vs locked 50**, fees **$173 vs $160**. Residual vs locked $1269 / PF1.68 / DD10.7%: **+2 trades, +$112, lower DD** — no original trade blotter in-repo to drop the 2 extras; not a data_source miss (`binance_usdm`, 52416 bars, window≤Aug14).
