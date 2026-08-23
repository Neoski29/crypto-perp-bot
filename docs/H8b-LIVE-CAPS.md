# H8b LIVE CAPS

Always-on **H8b `signal_15m_maker`** on **BTCUSDT** via **`ccxt.mexc` USDT-M swap only**.
No native HMAC client. **Withdraw never.** No other strategies.

Deposit cleared (2026-08-23): MEXC reported **equity=$1076.30 / avail=$1076.30 / flat**.
**Live entries UNLOCKED** when `fetch_balance` equity ≥ **$1000**. Size off the live balance (do not hard-code $1076.30).
Still: `ccxt.mexc` only · H8b `signal_15m_maker` · **2%** · lev **≤3×** · fees 6/8 · daily **−3%** · max **1/UTC day**. No smoke / no margin-cap unless Pedro asks. Cloud has no keys.

## Locked identity

| Cap | Value |
|-----|--------|
| Client | `ccxt.mexc` only (`defaultType=swap`) |
| Strategy | `h8b_fib_15m` / `signal_15m_maker` |
| Symbol | BTCUSDT (`BTC/USDT:USDT`) |
| Fees (sizing / BE) | maker **0.06%** (unverified tip) / taker **0.08%** (fill-verified) |
| Risk | **2% of live equity** (stop + maker-in + taker-out) |
| Leverage | **≤ 3× isolated** |
| Stop | fib786, skip if &lt; **0.4%** |
| Target | **+2.5R** · BE+fees at **+1R** · time-stop **90m** |
| Entries | **max 1 / UTC day** |
| Daily kill | **−3%** flatten + halt |
| Hybrid add | OFF |
| Withdraw / transfer | **never** |
| 1-contract smoke | OFF unless Pedro passes `--allow-smoke-1-contract` |

## Sizing (do not violate)

```
notional = (equity × 2%) / (stop_frac + maker_fee + taker_fee)
margin   = notional / min(leverage, 3)
```

- If live equity ≥ **$1000** → account unlocked; `can_enter=true` · `reason=armed_awaiting_signal` (deposit cleared at $1076.30).
- If live equity &lt; **$1000** → **skip**, `status=defer_until_topup` (watch/arm still OK).
- If a pending setup’s `required_margin_for_2pct > available` **or** stop &lt; 0.4% → skip **that signal** (`skip_insufficient_margin` / `stop_too_tight`). Do **not** flip the account to `defer_until_topup`.
- **Never** use `(2% / min_stop_0.4%) / 3× = 1.667× equity` as a global margin floor — that is always &gt; avail at lev≤3× and blocks live forever.
- `computed_book` uses **live** `fetch_balance` equity, never a hardcoded $76.
- **Never** margin-cap / 1.2% undersize. Size off **live** `fetch_balance`.
- Exchange min notional/margin: **skip** (do not force). 1-contract only with the explicit smoke flag, and only if that 1 contract is still ≤2% risk.

## Kill switches

- **Pause** — no new `create_order`; working position stays.
- **Flatten** — cancel working orders + reduce-only market close; halt new risk. No withdraw.
- **Daily −3%** — flatten + halt for the rest of the UTC day.
- **Max 1 / UTC day** — second live entry refused.
- **Lev cap 3×** — `create_order` raises if requested leverage &gt; 3.

## Cloud vs VPS vs Mac

Cloud agents have **no MEXC secrets**. This repo ships code only. `MexcCcxtBroker` stays dry-run / blocked without keys.

- **VPS (preferred always-on):** Docker + Caddy or Cloudflare Tunnel, `DASHBOARD_TOKEN` required. See `docs/always-on-vps.md`.
- **Mac (fallback):** `caffeinate` overnight if the VPS is down. See `docs/H8b-LIVE-MAC.md`. One live `create_order` process only.
