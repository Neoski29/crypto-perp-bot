# crypto-perp-bot

Paper-first **USDT-M perpetual** daytrading/scalping bot.  
**No live order placement.** Live MEXC is stubbed until paper gate + human sign-off.

## Stretch metrics vs risk

The 20%/week scoreboard target is **metrics only**. Sharpe, drawdown limits, and kill switches are **never** loosened to chase returns. The learning loop **rejects** any update that would weaken risk.

## Paper gate (before any live $)

Required before considering live (not implemented here):

| Gate | Status in this package |
|------|------------------------|
| Sharpe ≥ 1 after fees | Tracked as paper-gate flag / ops checklist |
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
# after pip install -e .:
perp-bot status
perp-bot scan

# Tests
pytest -q
```

## EXECUTION_MODE

- Default: `EXECUTION_MODE=paper` (env + config).
- Paper matching engine simulates fills with fees.
- `MexcClientStub` provides the future live interface; **`place_order` always raises**.
- Secrets: `.env` only (gitignored). `.env.example` has placeholders.  
  **Trade-only API key later; withdrawals OFF.**

## Fees (MEXC API rates, not UI promo)

- Maker **0.06%** (`0.0006`)
- Taker **0.08%** (`0.0008`)
- Fee-aware edge checks; skip if fees eat edge; 2× fee stress helper available.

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

Paper default is **`vwap_funding_ab`** (`VwapFundingStrategy`): Setup A (5m VWAP reclaim) and Setup B (funding fade), with OI traps, ATR stops/trail meta, and maker-preferring intents. `PlaceholderMomentumStrategy` remains importable for smoke. Live orders stay disabled.

## Architecture

```
market_data/      paper feed + universe gates
strategy_adapter/ StrategyAdapter + VwapFundingStrategy `vwap_funding_ab` (Setup A VWAP reclaim / Setup B funding fade + OI gates); PlaceholderMomentumStrategy kept for smoke
risk_engine/      all hard gates
execution/        PaperMatcher + MexcClientStub
learning_loop/    30 closes OR 3 days; one variable; reject risk-weaken
persistence/      SQLite
kill_switch/      flatten + halt + revoke stub
cli/              status / scan / smoke / kill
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
