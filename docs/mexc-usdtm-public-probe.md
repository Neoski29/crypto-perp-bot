# MEXC USDT-M public probe (LIVE LOCKED)

**Probed at:** 2026-08-23 01:13 UTC  
**From:** Cursor cloud VM, AWS `us-west-2` (Boardman, Oregon, US) — egress `34.223.203.178`  
**Scope:** Public REST only. No API keys used. No signed calls. No live orders. No withdraw.  
**Gate:** LIVE stays locked until **public + read-only** both pass. Public **passed**. Read-only **not run** (keys never requested).

---

## 1) Repo findings

Checked `main` and open/draft PRs 1–6. **There is no live MEXC USDT-M trading client.**

| Piece | Status |
|-------|--------|
| `MexcClientInterface` | ABC only: ticker / book / place / cancel / revoke |
| `MexcClientStub` | **Stub.** `get_ticker` / `get_orderbook` return fake empty data (`stub: True`). **`place_order` always raises** (`LIVE ORDER PLACEMENT DISABLED…`). `cancel_order` also raises. `revoke_api_key` is a no-op. |
| `PerpBot.client` | Always `MexcClientStub` |
| Settings | `MEXC_API_KEY` / `MEXC_API_SECRET` exist as empty env fields; never used for HTTP |
| Historical public fetch | `historical.py` + `real_fetch.py` call `https://api.mexc.com/api/v1/contract/kline/{BTC_USDT}` and funding history. Public market data only. |
| Live paper feed | `live_public.py` is **Binance USDM → OKX**. **No MEXC venue.** |
| Tests | `test_live_place_order_blocked` asserts stub raises even when `execution_mode="live"` |

Exact stub raise:

```python
# src/crypto_perp_bot/execution/mexc_stub.py
def place_order(self, **kwargs):
    raise RuntimeError(
        "LIVE ORDER PLACEMENT DISABLED. "
        "Paper gate … + human sign-off required. EXECUTION_MODE must stay paper."
    )
```

Internal symbol helper already maps `BTCUSDT` → **`BTC_USDT`** (`to_mexc_symbol` / `_symbol_mexc`). That matches the live public contract API.

---

## 2) Public probe results

**Exact USDT-M contract symbol:** `BTC_USDT`  
**Spot symbol (not perp):** `BTCUSDT`  
**Wrong contract symbol:** `BTCUSDT` → HTTP 200 + `success=false` + `code=1001` + `"Contract does not exist"` (not a geo block).

**Geo / block from this VM:** **None observed.** No HTTP 403 / 451 / Cloudflare challenge. Responses are JSON via Akamai (`x-cache`, NEL). Public contract + spot hosts all reachable from **US Oregon**.

Preferred official contract host: `https://contract.mexc.com`  
Repo host (also works): `https://api.mexc.com`  
Alias that also served ticker: `https://futures.mexc.com`

| URL | HTTP | App success | Latency | Symbol / payload | Notes |
|-----|------|-------------|---------|------------------|-------|
| `https://contract.mexc.com/api/v1/contract/ping` | 200 | `success=true` | 164 ms | server ts | |
| `https://contract.mexc.com/api/v1/contract/kline/BTC_USDT?interval=Min5` | 200 | `success=true` | 284 ms | 2000 bars, Δt=300s | 5m candles |
| `https://contract.mexc.com/api/v1/contract/kline/BTC_USDT?interval=Min15` | 200 | `success=true` | 194 ms | 2000 bars, Δt=900s | 15m candles |
| `https://contract.mexc.com/api/v1/contract/kline/BTCUSDT?interval=Min5` | 200 | **fail** `1001` | 151 ms | — | `"Contract does not exist"` |
| `https://contract.mexc.com/api/v1/contract/ticker?symbol=BTC_USDT` | 200 | `success=true` | 274 ms | **`BTC_USDT`** last≈77278.1 fair≈77273 index≈77260.2 | mark/fair in ticker |
| `https://contract.mexc.com/api/v1/contract/fair_price/BTC_USDT` | 200 | `success=true` | 155 ms | **`BTC_USDT`** fair≈77273.3 | dedicated mark/fair |
| `https://contract.mexc.com/api/v1/contract/index_price/BTC_USDT` | 200 | `success=true` | 161 ms | **`BTC_USDT`** index≈77260.2 | |
| `https://contract.mexc.com/api/v1/contract/detail?symbol=BTC_USDT` | 200 | `success=true` | 232 ms | **`BTC_USDT`** `BTC_USDT PERPETUAL` settle=USDT | |
| `https://contract.mexc.com/api/v1/contract/funding_rate/BTC_USDT` | 200 | `success=true` | 154 ms | **`BTC_USDT`** funding=0.0001 cycle=8h | |
| `https://api.mexc.com/api/v1/contract/ping` | 200 | `success=true` | 158 ms | | same contract API on repo host |
| `https://api.mexc.com/api/v1/contract/kline/BTC_USDT?interval=Min5` | 200 | `success=true` | 164 ms | 2000 bars, Δt=300s | |
| `https://api.mexc.com/api/v1/contract/kline/BTC_USDT?interval=Min15` | 200 | `success=true` | 256 ms | 2000 bars, Δt=900s | |
| `https://api.mexc.com/api/v1/contract/ticker?symbol=BTC_USDT` | 200 | `success=true` | 148 ms | **`BTC_USDT`** | |
| `https://api.mexc.com/api/v1/contract/fair_price/BTC_USDT` | 200 | `success=true` | 162 ms | **`BTC_USDT`** | |
| `https://api.mexc.com/api/v1/contract/index_price/BTC_USDT` | 200 | `success=true` | 157 ms | **`BTC_USDT`** | |
| `https://api.mexc.com/api/v1/contract/detail?symbol=BTC_USDT` | 200 | `success=true` | 184 ms | **`BTC_USDT`** | |
| `https://api.mexc.com/api/v1/contract/funding_rate/BTC_USDT` | 200 | `success=true` | 158 ms | **`BTC_USDT`** | |
| `https://futures.mexc.com/api/v1/contract/ticker?symbol=BTC_USDT` | 200 | `success=true` | 338 ms | **`BTC_USDT`** | alias host |
| `https://api.mexc.com/api/v3/ping` | 200 | `{}` | 156 ms | | spot |
| `https://api.mexc.com/api/v3/klines?symbol=BTCUSDT&interval=5m&limit=5` | 200 | list of 5 bars | 145 ms | spot **`BTCUSDT`** | not perp |
| `https://api.mexc.com/api/v3/klines?symbol=BTCUSDT&interval=15m&limit=5` | 200 | list of 5 bars | 166 ms | spot **`BTCUSDT`** | not perp |
| `https://api.mexc.com/api/v3/ticker/24hr?symbol=BTCUSDT` | 200 | ok | 191 ms | spot **`BTCUSDT`** last≈77243.5 | |
| `https://api.mexc.com/api/v3/ticker/price?symbol=BTCUSDT` | 200 | ok | 86 ms | spot **`BTCUSDT`** | |

Docs: [contract API](https://mexcdevelop.github.io/apidocs/contract_v1_en/) (`https://contract.mexc.com`) and [futures integration](https://www.mexc.com/api-docs/futures/integration-guide) (`https://api.mexc.com`). Both hosts answered the same `/api/v1/contract/*` paths from this VM.

---

## 3) Pedro checklist (no secrets)

**Never paste API keys or secrets in chat, email, or GitHub.**

### Now — read-only key only

1. Log in on official MEXC → profile → **API Management** → Create API Key.  
   Official note: [Create API Key](https://www.mexc.com/api-docs/futures/integration-guide).
2. Label it e.g. `paper-read-only` (not “live trade”).
3. Enable **read / view** for **Futures / contract account + market** only (balances, positions, orders *query*).
4. **Disable / leave unchecked:**
   - Futures **trade / order placement**
   - Spot **trade**
   - **Withdraw**
   - **Transfer** (internal / wallet) if shown
5. Bind **IP whitelist** to the host that will call the API (static VPS IP). Unbound keys expire in **90 days**; bind is strongly recommended.
6. Complete 2FA. Copy secret **once** into a local password manager / `.env` that is **gitignored**. Do not send it to any agent.
7. After this key exists, a later **read-only** probe (account/position endpoints, signed, no orders) can run from the whitelisted host. That is the next gate. **Not done here.**

Futures order-placement permission typically requires completed KYC. A read-only key should not need trade permission.

### Later only — trade-capable key (still LIVE LOCKED until paper gate + human sign-off)

1. Create a **second** key. Do not reuse the read-only secret.
2. Enable futures **trade / order** only.
3. **Withdraw OFF.** Transfer OFF unless a dedicated transfer key is required later (default: off).
4. Restrict trading pairs to `BTC_USDT` if the UI allows.
5. IP whitelist the always-on host only (not a sleeping laptop, not a phone).
6. Keep the read-only key for monitoring; use the trade key only after public + read-only + paper gate + sign-off.

---

## 4) Cheap always-on host

**This Oregon US VM reached MEXC public REST.** No 403/451/Cloudflare block on public endpoints. So a US VPS is **not automatically unusable for public market data**.

That is **network reach**, not account eligibility. MEXC’s user agreement lists prohibited residencies including **US, UK, Singapore, Hong Kong, Mainland China, Canada** (and others). Do not use a VPS to fake residency. Host choice here is only “can the box stay up and talk to `contract.mexc.com` / `api.mexc.com`”.

| Option | Why |
|--------|-----|
| **Hetzner CX** (Falkenstein / Helsinki) | Cheap always-on, EU IP, typically fine for public REST |
| **DigitalOcean / Lightsail Tokyo or Frankfurt / Amsterdam** | Small $4–6 droplets; JP often cited by MEXC spot docs for *stable API access* |
| **Contabo VPS** (DE) | Cheap 24/7 if you accept noisier neighbors |
| Cursor cloud / this box | Fine for **one-shot public probes**; not a 24/7 bot host |

**Avoid as 24/7 bot host:** a Mac laptop (sleep / lid / Wi‑Fi drops kills the paper loop). Phone is for **viewing** a hosted dashboard URL, not for running the process.

If a later **signed** read-only call fails with 403/451 from a US IP, move the always-on box to **JP / DE / NL / FI** and re-probe. Do not treat this public-pass as a signed-key pass.

---

## Gate

| Check | Result |
|-------|--------|
| Public USDT-M klines 5m / 15m | **PASS** (`BTC_USDT`) |
| Public ticker / fair (mark) / index | **PASS** |
| Geo / CF / 403 / 451 from this VM | **None** |
| Live MEXC adapter | **Does not exist** (stub only) |
| Read-only signed probe | **Not run** — do not send keys |
| Live orders | **LOCKED** |

**LIVE still gated until public + read-only pass.** Public passed. Next step is Pedro creating a **read-only, withdraw-off, IP-whitelisted** key locally — never in chat — then a signed read-only probe from the whitelisted host.
