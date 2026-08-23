# crypto-perp-bot

Paper-first **USDT-M perpetual** daytrading/scalping bot.  
**No live order placement.** Live MEXC is stubbed until paper gate + human sign-off.


## Paper watch UI (Mac) — H8b live paper

Multi-day **H8b** paper on **BTCUSDT** (public 5m → signals → **simulated fills**).
**LIVE LOCKED** — no real MEXC / Binance orders, no wallet transfer.

1. `git clone https://github.com/Neoski29/crypto-perp-bot.git && cd crypto-perp-bot`
2. `python3 -m venv .venv && source .venv/bin/activate`
3. `pip install -e .`
4. `perp-bot dashboard` → opens **http://127.0.0.1:8787**
5. Tap **Start H8b paper**. Leave the window open (or restart later — positions / pause persist).

One screen: **H8b** / **PAPER** / **LIVE LOCKED**, account value, profit today, open trades, pending fib618 limit, recent fills.
Venue is labeled (Binance USDM `BTCUSDT.P` public 5m, or OKX if Binance is blocked).
Pause stops new entries; **Exit** closes paper trades only. Transfer-to-wallet stays disabled.

Rules: `docs/H8b-BTCUSDT-15m-fib-maker-reclaim.md`. Same command after a Mac reboot resumes the paper book from SQLite.

### Mac SSL (`CERTIFICATE_VERIFY_FAILED`)

The dashboard public 5m client uses **certifi** automatically (`pip install -e .` is enough). If a python.org / Homebrew Python still fails issuer checks:

- python.org installer: run `Install Certificates.command` in `/Applications/Python 3.x/`
- or one-liner in the same venv, then restart the dashboard:

```bash
export SSL_CERT_FILE="$(python3 -c 'import certifi; print(certifi.where())')"
```

## Stretch metrics vs risk

The 20%/week scoreboard target is **metrics only**. Sharpe, drawdown limits, and kill switches are **never** loosened to chase returns. The learning loop **rejects** any update that would weaken risk.

## Paper gate (before any live $)

Required before considering live (not implemented here):

| Gate | Status in this package |
|------|------------------------|
| Sharpe ≥ 1 after fees | Stub metric on `status` (display only); ≥1 remains ops checklist |
| DD limit enforced | Daily loss circuit breaker + 1% risk/trade |
| 2× fee stress path | `edge_survives_fees(..., stress_mult=2)` |
| Kill switch tested | Flatten all + halt; revoke-API-key stub |
| Live orders | **Disabled** (`MexcClientStub.place_order` raises) |

## Quick start

```bash
cd /workspace/crypto-perp-bot
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
# or: pip install -r requirements.txt && pip install -e .

cp .env.example .env   # EXECUTION_MODE=paper

# CLI
python -m crypto_perp_bot.cli.main status
python -m crypto_perp_bot.cli.main scan
python -m crypto_perp_bot.cli.main smoke
# Multi-day / overnight-style paper smoke (deterministic seed):
python -m crypto_perp_bot.cli.main paper-run --days 3
python -m crypto_perp_bot.cli.main sim --bars 864
# after pip install -e .:
perp-bot status
perp-bot scan
perp-bot paper-run --days 3

# Tests
pytest -q
```



## Multi-day paper smoke

`paper-run` / `sim` advances the paper feed across many **5m bars** (288 bars ≈ 1 day),
running strategy → risk → paper matcher each bar. Results (equity, closed trades) are
persisted in SQLite so a subsequent `status` reflects the run.

```bash
# 3 calendar days of 5m bars (~864 bars), seed 42
python -m crypto_perp_bot.cli.main paper-run --days 3 --seed 42

# Exact bar count
python -m crypto_perp_bot.cli.main sim --bars 500 --seed 7
```

Summary JSON includes `equity_start` / `equity_end`, `pnl_total`, closed trade count,
`win_rate`, `expectancy_after_fees` (mean PnL/trade), `max_drawdown` ($ and %), and `sharpe_stub`.
Max DD is measured from the per-bar equity curve during the run. Live orders stay blocked.
Default flattens open positions at end (`--no-flatten` to leave them open).
Open positions and strategy trail / `effective_stop` state are **persisted in SQLite**
and reloaded on bot startup, so a long-running or interrupted paper path can resume
with the same stops (never widen after restart). Batch `paper-run` still flattens by
default for clean sim summaries; use `--no-flatten` when you need overnight honesty.
**Note:** the paper feed is a random walk — not a real edge backtest.


## Real-data paper harness

Judge Setup A/B on **historical** USDT-M perps with honest fees (not random walk).
**Paper only — never unlocks live.**

```bash
python -m crypto_perp_bot.cli.main paper-run --real --days 90 --symbols BTCUSDT,ETHUSDT
# after pip install -e .:
perp-bot paper-run --real --days 90 --symbols BTCUSDT,ETHUSDT
```

- Universe: BTCUSDT + ETHUSDT (SOLUSDT only if live depth/spread gates pass).
- Data: prefer MEXC public REST (`api.mexc.com` kline + funding history), cached under
  `data/raw/`. If MEXC is thin/unavailable, Binance USDT-M public futures klines are
  used as proxy and **labeled** in the report. OI history often missing → `oi_known=false`
  with coverage %.
- Fees locked: maker 0.06% / taker 0.08%. Maker@mid; bar gap-through → taker at worse
  side + 1 bp. Funding applied on open notional at each funding stamp.
- Sim: decide on 5m close only; 1% equity risk; **fixed 3×** (staged unlocks OFF);
  progressive trail + BE+fees at +1R; max 1 position; hybrid add ON; daily −3% kill.
- Reports: JSON + markdown under `data/reports/` (per-symbol + combined) with
  equity curve, Sharpe stub, max DD, expectancy, win rate, trade count, fee drag %,
  and `data_quality` (oi_coverage, funding_coverage, gaps).
- Pass/fail checklist (≥100 closes, Sharpe≥1, max DD≤15%, PF≥1.3, expectancy>0 after
  2× fee stress) is informational only — **does not unlock live**. No knob chasing on fail.



## Open position persistence (paper)

SQLite `open_positions` stores each paper position (symbol, side, size/legs, entry,
stop/trail, leverage, fees context, add/original size meta) plus strategy `_live`
trail fields (`effective_stop`, `bars_open`, `stop_distance`, setup, R-trail mults).
On startup, `PerpBot` reloads into `PaperMatcher` and restores strategy trail state so
paper-gate days are not silently flattened by a process restart. Stops still obey
never-widen after reload.

## Reading `status` Sharpe stub

`status` prints equity, closed-trade count, open-position summary, and a **Sharpe stub**
computed from the closed-trade PnL series (after fees):

- Annualized as `(mean/std) * sqrt(252)` over per-trade returns (`pnl / equity_before`).
- If fewer than 5 closed trades (or zero vol), prints `n/a` with the reason.
- **Does not** auto-pass a Sharpe≥1 paper gate — the ≥1 threshold is shown as an ops
  checklist note only.

```bash
python -m crypto_perp_bot.cli.main status
python -m crypto_perp_bot.cli.main status --json-out
```

## EXECUTION_MODE

- Default: `EXECUTION_MODE=paper` (env + config).
- Paper matching engine simulates fills with fees.
- `MexcClientStub` is what the bot uses; **`place_order` always raises**.
- Live venue client is **`MexcCcxtClient` (`ccxt.mexc`)** for place/cancel/positions — **not wired**, writes stay **LIVE LOCKED** until Pedro $ cap. Native HMAC is fee-verify diagnostic only.
- Secrets: `.env` only (gitignored). `.env.example` has placeholders.  
  **Trade-only API key later; withdrawals OFF.**

## Fees (MEXC API rates, not UI promo)

- Maker **0.06%** (`0.0006`)
- Taker **0.08%** (`0.0008`)
- Fee-aware edge checks; skip if fees eat edge; 2× fee stress helper available.
- Optional probe only (not H8b live): `python3 scripts/mexc_fee_verify.py [--via=ccxt|native]` — see `docs/mexc-fee-verify.md`. Default **ccxt**. Pedro Mac: ccxt create/fill **OK** (taker ≈ 8.0 bps); native HMAC still **500** (request shape, not region). LIVE strategy stays locked.

## Risk rules (enforced in Order/Risk engine)

1. **Max 1% of bot equity** risk per trade (hard reject).
2. **Leverage** start **2–3× isolated**. Staged unlock after proof: **3× → 5× → 8× → 15×** (persisted).  
   If liquidation distance cannot be proven **> stop distance (after fees)** → **HARD CAP 5×**.
3. **Hybrid add** (all must pass):
   - (a) bank/lock profit first  
   - (b) at most **one** add, size **≤ 50%** of original  
   - (c) combined remaining risk if both stops hit **≤ 1%** equity (at add decision)  
   - (d) **tighter trail** on whole position after add  
   - No add if funding adverse or spread blown vs config.
4. **Never widen stops.** Progressive R-multiple trailing via `meta["trail"]`
   (`m1` / `m15` / `m25`). At **+1R**, trail locks to **break-even + fees**
   (long: `entry*(1+2*taker_fee)`; short: mirror), not merely 1.0×ATR from mark.
5. **Daily kill / circuit breaker**: flatten all + halt. `revoke_api_key()` stub (no-op in paper).

## Universe

- Config for top ~20 USDT-M by volume with gates: spread ≤ ~3 bps, depth within 10 bps ≥ ~$50k, volume tier.
- First ~100 paper trades prefer **BTC / ETH / (optional SOL)**.
- If gates disabled → **BTC+ETH only**.

## Default strategy

Dashboard **Start** runs **H8b** (`h8b_fib_15m`) on BTCUSDT live paper (15m fib-hold maker reclaim). CLI `paper-run` / random-walk smoke still default to **`vwap_funding_ab`**. Live orders stay disabled.

## Architecture

```
market_data/      paper feed + universe gates
strategy_adapter/ StrategyAdapter + VwapFundingStrategy `vwap_funding_ab` (Setup A VWAP reclaim / Setup B funding fade + OI gates); PlaceholderMomentumStrategy kept for smoke
risk_engine/      all hard gates
execution/        PaperMatcher + MexcClientStub
learning_loop/    30 closes OR 3 days; one variable; reject risk-weaken
persistence/      SQLite (closed trades, learning, open positions + trail `_live`)
kill_switch/      flatten + halt + revoke stub
cli/              status / scan / smoke / paper-run / sim / kill
```

## Learning loop

- Review every **30 closes OR 3 days** (whichever first).
- Change **one** tunable on the default `vwap_funding_ab` strategy at a time:
  `vwap_buffer_bps`, `vol_mult`, `funding_skip`, `funding_fade_enter`,
  `atr_stop_mult`, `trail_m1`, `trail_m15`, `trail_m25`.
- Accepted knobs are applied to the live `VwapFundingStrategy` and persisted (reloads on restart).
- Old placeholder knobs (`momentum_bps`, `stop_bps`, …) are **not** on the default bot path.
- **Reject** updates that widen stops, raise `funding_skip`, loosen trails, or touch immutable
  risk ceilings (1% equity / leverage caps — learning never touches the risk engine hard caps).
- No LLM every bar. State persisted in SQLite.

## Safety

- No sandwich/MEV code.
- No live orders.
- Kill path stubs API-key revoke for future live ops.
