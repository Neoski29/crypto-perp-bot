# H8b LIVE CAPS

Always-on **H8b `signal_15m_maker`** on **BTCUSDT** via **`ccxt.mexc` USDT-M swap only**.
No native HMAC client. **Withdraw never.** No other strategies.

Deposit cleared (2026-08-23): MEXC reported **equity=$1076.30 / avail=$1076.30 / flat**.
**Live entries UNLOCKED** when `fetch_balance` equity ≥ **$1000**. Size off the live balance (do not hard-code $1076.30).
Still: `ccxt.mexc` only · H8b `signal_15m_maker` · **prefer full 2%** · lev **≤3×** · fees 6/8 · daily **−3%** · max **1/UTC day**. Pedro unlocked **undersize-to-fit** when full 2% margin does not fit avail (effective risk &lt;2%). No 1-contract smoke unless Pedro asks. Cloud has no keys.

## Locked identity

| Cap | Value |
|-----|--------|
| Client | `ccxt.mexc` only (`defaultType=swap`) |
| Strategy | `h8b_fib_15m` / `signal_15m_maker` |
| Symbol | BTCUSDT (`BTC/USDT:USDT`) |
| Fees (sizing / BE) | maker **0.06%** (unverified tip) / taker **0.08%** (fill-verified) |
| Risk | **2% of live equity** preferred (stop + maker-in + taker-out). Undersize-to-fit if that margin &gt; avail → effective risk **&lt;2%**. Never lev&gt;3×. |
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
- If a pending setup’s `required_margin_for_2pct > available` → **size down** to max notional that fits `available` at lev≤3× (`sized_to_avail_margin`, `risk_pct_effective` &lt; 0.02). Prefer full 2% when margin allows. Do **not** skip forever and do **not** flip the account to `defer_until_topup`.
- If even **min venue size** (1 contract / ~$7.7 notional) cannot fit avail → skip that signal (`skip_insufficient_margin`). Not smoke.
- If stop &lt; 0.4% → skip that signal (`stop_too_tight`).
- **Never** use `(2% / min_stop_0.4%) / 3× = 1.667× equity` as a global margin floor — that is always &gt; avail at lev≤3× and blocks live forever.
- `computed_book` uses **live** `fetch_balance` equity, never a hardcoded $76.
- Size off **live** `fetch_balance`. Live place / fill receipts expose **size** (contracts) + **notional** + **risk_pct_effective**.
- 1-contract smoke only with the explicit flag, and only if that 1 contract is still ≤2% risk.

## Reading `last_gate` (stale-packet trap)

`last_gate` is only written when a **signal reaches the gate**. At `strategy_signals_today=0` it can be older than the running code, so an upgraded process could still serve a skip string its own gate would never emit (that is what made Toronto look like it was skipping on 2026-08-24 while `caps.size_model` already said `full_2pct_prefer_undersize_to_fit`).

- Every gate packet is stamped `gate_rev` (`undersize_to_fit_v2`), `caps_size_model` and `margin_cap_downsize`.
- On restore, a `last_gate` with a missing/older `gate_rev` is **dropped** and reported once as `dropped_stale_gate`.
- `gate_preview` re-runs the gate on **live** equity/avail at every read and is never persisted, so it cannot go stale. With a pending setup it previews that setup; with none it probes the worst allowed stop (0.4%). A preview never places.
- `entry_readiness.size_model` is never `null` — with no pending setup it reports the account-level model.

Balance reads are `ccxt.mexc.fetch_balance({'type': 'swap'})` only. ccxt routes that to `contractPrivateGetAccountAssets` (`GET api.mexc.com/api/v1/private/account/assets`); that URL in `last_error` is ccxt's request, not a native HMAC client. A balance error that has since cleared is no longer reported as current.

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
