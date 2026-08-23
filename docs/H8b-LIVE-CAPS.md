# H8b LIVE CAPS

Always-on **H8b `signal_15m_maker`** on **BTCUSDT** via **`ccxt.mexc` USDT-M swap only**.
No native HMAC client. **Withdraw never.** No other strategies.

Elon/Trader confirm (2026-08-23): **ARM/WATCH OK**. **DEFER live entries** until `fetch_balance` equity is **~$1000** after top-up. Gate: full **2%** @ stop **≥0.4%** · lev **≤3×**. Do **not** size as margin-cap (~1.2% equity). Do **not** assume the top-up until the balance shows it. No 1-contract smoke unless Pedro asks.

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

- If live equity &lt; **$1000** → **skip**, `status=defer_until_topup` (watch/arm still OK).
- If `required_margin_for_2pct > available` → **skip**, `status=defer_until_topup`.
- Dashboard flag at ~$76: `can_enter=false` · `reason=defer_until_topup` · `margin_need≈127` · `avail≈76`.
- **Never** downsize to “use the $76 as 3× margin” (~1.2% equity risk). That is not the paper model.
- Size off **live** `fetch_balance`. Do not hard-code $1076.
- Exchange min notional/margin: **skip** (do not force). 1-contract only with the explicit smoke flag, and only if that 1 contract is still ≤2% risk.

A 0.4% stop at 2% risk needs ~1.67× equity as isolated margin at 3×, so **tight 0.4% setups stay deferred even after top-up**. Wider H8b stops can clear the per-trade gate once available ≥ the $126.67 floor.

## Kill switches

- **Pause** — no new `create_order`; working position stays.
- **Flatten** — cancel working orders + reduce-only market close; halt new risk. No withdraw.
- **Daily −3%** — flatten + halt for the rest of the UTC day.
- **Max 1 / UTC day** — second live entry refused.
- **Lev cap 3×** — `create_order` raises if requested leverage &gt; 3.

## Cloud vs Mac

Cloud agents have **no MEXC secrets**. This repo ships code only. `MexcCcxtBroker` stays dry-run / blocked without keys. Pedro runs overnight on the Mac (see `docs/H8b-LIVE-MAC.md`).
