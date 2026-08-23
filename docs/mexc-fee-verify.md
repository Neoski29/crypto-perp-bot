# MEXC futures fee-verify (LIVE strategy LOCKED)

`scripts/mexc_fee_verify.py` is a **fee-verify-only** OPEN-API probe. It does not start H8b, does not run a live loop, and caps size at **vol=1**. No secrets in this repo.

```bash
python3 scripts/mexc_fee_verify.py
# one stdout line:
# fee_verify maker_bps=? taker_bps=? method=far_cancel|min_roundtrip success=true/false detail=...
```

Env: `MEXC_API_KEY` + `MEXC_API_SECRET` (never printed). `MEXC_FEE_VERIFY_ROUNDTRIP=0` skips min market open+close.

## RCA — `order/create` code=500 (writes blocked)

**Cause:** OPEN-API **write gate** on this UID/key/region. MEXC returns a generic `success=false code=500 Internal error` on **every write POST**. This is **not** a bad signature, missing create field, or bad BTC_USDT size.

Evidence on Pedro’s trade key (reads OK, writes dead):

| Call | Result |
| --- | --- |
| GET asset / positions / fee rates | OK |
| HMAC OPEN-API sign | OK (no **602**) |
| POST `/order/create`, `/order/submit`, `/position/change_leverage` on **api.mexc.com** | **500 Internal error** (far and near limit, isolated lev5, vol=1) |
| Same writes after retries | **510** too frequent (rate limit — stop) |
| POST **contract.mexc.com** | HTTP **403** (host retired 2026-01-19; use `https://api.mexc.com`) |
| UI “Order Placing” | ON — **does not** unlock OPEN-API writes by itself |

If the key lacked Order Placing, docs name **511** / **704**, not 500. IP mismatch is **406**. Trading forbidden is **6001**. Pedro is getting the **generic 500** the integration guide itself uses as the failure example (`系统内部错误`). Same 500 on `change_leverage` proves it is not “wrong price/vol”.

Likely venue-side reasons (MEXC Support / API Telegram must confirm which):

1. **Region / regulatory API-futures block** — Jun 2026 fee note: “API product availability may vary by region.”
2. **Key created before Futures API writes** (launched **2026-03-31**) and never **recreated** with Futures Order Placing after KYC.
3. **Web/App futures ≠ OPEN-API writes** — UI can trade; OPEN-API place stays gated.
4. Risk-control / futures-agreement / advanced KYC sometimes wrapped as 500 instead of 6009/6026.

**Not the cause:** kv vs JSON sign (602 fixed); missing `ts` or `positionType` on create (those are **not** create request fields); minVol/volUnit (minVol=1, vol=1); priceUnit 0.1.

BTC_USDT contract (Pedro): `minVol=1`, `volUnit=1`, `priceUnit=0.1`, `contractSize=0.0001`.

Fees (paper must use **API**, not UI promo):

| Source | Maker | Taker |
| --- | --- | --- |
| GET `tiered_fee_rate/v2` `realMakerFee` / `realTakerFee` | **0.0006** (6 bps) | **0.0008** (8 bps) |
| GET `contract/fee_rate` | 0 | 0.0001 |
| MEXC API Futures fee note (from 2026-06-01) | 0.06% | 0.08% |

## Official `/api/v1/private/order/create` fields

Permission: **Order Placing**. Body JSON camelCase. Host: `https://api.mexc.com`.

| Field | Required | Notes |
| --- | --- | --- |
| `symbol` | yes | `BTC_USDT` |
| `price` | yes | decimal; tick `priceUnit` |
| `vol` | yes | contract count; cap 1 |
| `side` | yes | 1 open long, 2 close short, 3 open short, 4 close long |
| `type` | yes | 1 limit, 2 post-only, 5 market |
| `openType` | yes | 1 isolated, 2 cross |
| `leverage` | when **opening** | isolated lev5 here |
| `externalOid` | no | unique client id |
| `positionMode` | no | 1 hedge, 2 one-way; must match account |
| `reduceOnly` | no | **one-way only** |
| `positionId` | no | close path |

**Do not send on create:** `ts` (success **response** only), `positionType` (used on `/position/change_leverage`, not create).

## Pedro checklist — unlock writes

Do this on the **same UID** as the trade key. Recheck with **one** `create` after each change (avoid 510).

1. **KYC** — Futures Order Placing cannot be enabled without it ([integration guide](https://www.mexc.com/api-docs/futures/integration-guide)).
2. **Futures agreement** — Web/App: open Futures once, accept the futures / risk agreement, confirm the account can place a **manual** BTC_USDT order.
3. **API Management → create a new key** (do not only edit a pre-2026-03-31 key). Notes filled; “Risk Reminders for API Users” ticked.
4. **Futures key scope only** (Spot all off; Withdraw off):
   - Account → **View Account Details**
   - Trade → **View Order Details**
   - Trade → **Order Placing** ON  
   If the UI still shows Order Placing as “Not Supported”, writes will stay 500 — contact [MEXC API Support](https://t.me/MEXCAPIsupport).
5. **API Trading / OPEN-API** — if the form has a separate **API Trading** / **Futures API** toggle from Web/App, turn it **ON**. UI Order Placing ON is not enough.
6. **IP whitelist**
   - **Empty:** key works from any IP, **90-day** expiry; renew under My API Key → Renew.
   - **Set:** must include the **exact outbound IPv4** of the box that runs the script. Wrong IP is **406**, not 500 — still fix it if set.
7. **Position mode** — Futures UI hedge vs one-way must match `GET /api/v1/private/position/position_mode` (1 hedge, 2 one-way). Script sends `positionMode` to match; do not switch mode with open orders.
8. **Region** — if the UID is in a jurisdiction where API Futures is withheld, Support must say so; no client field fixes 500.
9. **Host** — only `https://api.mexc.com`. `contract.mexc.com` POST = 403.
10. After unlock, run `python3 scripts/mexc_fee_verify.py` **once**. Success line has `success=true`. If still `write_gate_500`, paste the one-liner to API Support (no keys).

LIVE H8b stays locked until writes work **and** paper gate + human sign-off.