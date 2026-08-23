# MEXC futures fee-verify (LIVE strategy LOCKED)

`scripts/mexc_fee_verify.py` is **diagnostics only**. No H8b loop. vol=1 contract. No secrets in this repo.

**Live venue client is `ccxt.mexc` only** (`crypto_perp_bot.execution.mexc_ccxt.MexcCcxtClient`). Native HMAC is leftover diagnostic — **not** a live-path blocker. Do not chase native sign-shape 500s.

Bot / H8b writes stay off. **No always-on H8b until Pedro $ cap + human sign-off.**

```bash
pip install 'ccxt>=4.5'   # or: pip install -e ".[live]"
python3 scripts/mexc_fee_verify.py                # --via=ccxt (default)
python3 scripts/mexc_fee_verify.py --via=native   # HMAC diagnostic only
# one line:
# fee_verify maker_bps=? taker_bps=? method=far_cancel|min_roundtrip success=true/false detail=...
```

`MEXC_API_KEY` + `MEXC_API_SECRET` (never printed). `MEXC_FEE_VERIFY_ROUNDTRIP=0` skips the min market fill.

## Fill-verified (Pedro Mac CA, ccxt)

`ccxt.mexc.create_order` on `BTC/USDT:USDT` swap **succeeded** on the same HTTP path:

`POST https://api.mexc.com/api/v1/private/order/create` (`contractPrivatePostOrderCreate`).

Market open+close **1 BTC_USDT contract** → `takerFee` ≈ **8.0 bps** both legs; `makerFee` 0 on those market fills. Flat after.

ccxt `create_swap_order` sets `vol = float(amount_to_precision(amount))`. MEXC `vol` is **contracts**. Pass **amount=1**, never 1 BTC (`0.0001` would be 1e-4 contracts). Market type maps to **6** (not 5). Headers: `ApiKey`, `Request-Time`, `Content-Type: application/json`, `source: CCXT`, `Signature`. Sign string: `apiKey + timestamp + compact JSON body`.

## Via

| Via | What it hits |
| --- | --- |
| **ccxt** (default, live path) | `create_order('BTC/USDT:USDT', …, amount=1)` then cancel. Optional min market open+close. |
| **native** | Diagnostic HMAC `POST /order/create` then `/submit`. Still 500 vs ccxt on Pedro’s key — **signer/request shape**, not region/account gate. |
| **both** | ccxt first, native only if ccxt misses. |

**Not called:** `POST /order/submit_batch` — market-maker accounts only.

Cloud has no Pedro secrets. When Pedro’s cap is set, Neo runs `--via=ccxt` and reads **fill** bps.

**GET-only 6/8 bps is not a pass.** `maker_bps` / `taker_bps` are **fill** fields (`makerFee`/`takerFee`/`deals.fee`). Schedule rates go in `detail` as `get_fees=…` only.

## RCA — native 500 is request shape, not region

Pedro Mac CA: **same UID / same key / same path** — ccxt create **OK**, native HMAC create **500 Internal error**. Account/region/OPEN-API gate is **not** the issue.

Native GET and HMAC algorithm are fine (no 602). Extra native headers (`source: web` / `OPEN-API`, `Recv-Window`, `Language`) and body types (`vol`/`price` as ints, market `type=5`) do not match ccxt. **Stop inventing native sign fixes as live blockers.** Use ccxt.

`contract.mexc.com` POST **403** (host retired 2026-01-19). Host: `https://api.mexc.com`. After spam: **510** — stop.

BTC_USDT: minVol=1, volUnit=1, priceUnit=0.1, contractSize=0.0001.

| Label | Maker | Taker | Use |
| --- | --- | --- | --- |
| Fill (Pedro market 1 contract) | 0 | 8.0 bps | **true fill** |
| GET `tiered_fee_rate/v2` real* | 0.0006 | 0.0008 | schedule only |
| API fee note (2026-06-01) | 0.06% | 0.08% | matches fill taker |

## Bot wiring

- `MexcCcxtClient` wraps `ccxt.mexc` for place / cancel / positions.
- Writes raise `LIVE LOCKED` unless `live_locked=False` (fee-verify / Neo only).
- `PerpBot` still uses `MexcClientStub`. No always-on H8b.

LIVE H8b stays locked until Pedro $ cap + paper gate + human sign-off.
