# H8b — BTCUSDT 15m fib-hold maker reclaim

Formal **PASS** candidate for multi-day **LIVE PAPER** (simulated fills only).
**LIVE exchange keys stay LOCKED.** No real MEXC / Binance / OKX order placement.

Universe: **BTCUSDT only** (Binance USDM `BTCUSDT.P` public 5m, or OKX `BTC-USDT-SWAP` if Binance is blocked). Venue is labeled in the dashboard.

## Decision clock (no lookahead)

- Build **15m signals from 5m OHLCV**.
- **UTC-aligned** 15m buckets only (`:00 / :05 / :10` five-minute opens → one 15m bar).
- Decide only on **closed** bars. The forming 5m / 15m candle is dropped.
- Swing window is the last **48 closed 15m bars BEFORE the signal bar** (signal bar is excluded).

## Fib formula (Trader H8b one-pager — do not change)

Let `range = swing_high − swing_low` on that 48-bar window.

| Side | Swing | Entry (fib 61.8) | Stop (fib 78.6) |
|------|--------|------------------|-----------------|
| Long | Upswing (swing low **before** swing high) | `swing_high − 0.618 × range` | `swing_high − 0.786 × range` |
| Short | Downswing (swing high **before** swing low) | `swing_low + 0.618 × range` | `swing_low + 0.786 × range` |

Same numbers as a standard retracement from the impulse extreme. Do not invert 618/786. Do not use close-to-close range.

## Fib-hold reclaim (signal)

Evaluated on the **closed 15m signal bar** only:

- **Long:** bar low tags `fib618` (`low ≤ fib618`), close **reclaims** above it (`close > fib618`), and close does not finish through the stop (`close > fib786`).
- **Short:** bar high tags `fib618` (`high ≥ fib618`), close **rejects** back below (`close < fib618`), and close does not finish through the stop (`close < fib786`).

If swing high/low sit on the same bar, skip.

## Entry / fills

- After the reclaim is confirmed on the **closed** 15m, rest a **LIMIT at fib618** (maker).
- Fill on a **later** 5m bar (not the signal 5m) so the reclaim close is known first:
  - **Maker** if that 5m trades the limit (`low ≤ fib618 ≤ high`).
  - **Taker** if the bar **gaps through** the limit (prior close on the safe side, open already through) at the worse side **+ 1 bp** slip.
  - If the limit is not touched, it **stays working** (no force fill).
- Pending limit is cancelled if: UTC day rolls, 5m trades through `fib786` before fill, or 90 minutes pass with no fill.

## Stops / targets / time

- Stop = `fib786`. **SKIP** the setup if stop distance `< 0.4%` of entry price.
- Take profit **+2.5R** from entry / stop distance.
- At **+1R**, move stop to **break-even + fees** (`entry × (1 ± 2 × taker_fee)`). **Never widen.**
- Time-stop **90 minutes** after fill (18 × 5m bars).
- Stop exits are **force taker**. Other exits use the paper taker (bid/ask) path.

## Risk / gates (locked)

- Risk **2% of paper equity** per trade (notional sized so stop + round-trip fees ≈ 2%).
- Leverage **3×** isolated. Hybrid add **OFF**. Max **1 position**.
- Max **1 new entry per UTC day** (the signal consumes the day even if the limit never fills).
- Daily **−3%** equity kill: flatten paper positions and halt new risk for the rest of that UTC day (Resume on the dashboard, or auto-clear at next UTC midnight).
- Spread **≤ 3 bps**. Skip if unknown / blown.
- Skip if **2.5R edge `< ~0.14%`** (14 bps) — the round-trip fee floor (taker/taker + 1 bp slip).

## Fees / funding (paper)

- Maker **0.02%** / taker **0.06%** + **1 bp** slip on gap-through / taker fills.
- Funding is applied on **open notional** when public funding stamps are available (longs pay when rate > 0).

## Persistence / dashboard

- Open paper positions, trail / `_live` stops, pending fib618 limit, and pause/halt persist in the existing SQLite store.
- Dashboard Start runs this H8b paper loop (public 5m → signals → paper fills). It does **not** seed RNG demo trades.
- Pause stops new entries; open paper trades stay open. Exit closes paper trades only.
- **Transfer to wallet** stays a disabled stub. `MexcClientStub.place_order` always raises. Live venue client is `MexcCcxtClient` (ccxt.mexc) — not wired; no always-on H8b until Pedro $ cap.

## What this is not

- Not live trading. Not a transfer-to-wallet path.
- Not a new 90-day historical harness run. The module can be reused later; this spec is for **multi-day live paper**.
