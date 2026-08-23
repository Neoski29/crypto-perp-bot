# MEXC futures fee-verify (LIVE strategy LOCKED)

`scripts/mexc_fee_verify.py` is **fee-verify only**. No H8b loop. vol=1. No secrets in this repo.

```bash
python3 scripts/mexc_fee_verify.py
# one line:
# fee_verify maker_bps=? taker_bps=? method=far_cancel|min_roundtrip success=true/false detail=...
```

`MEXC_API_KEY` + `MEXC_API_SECRET` (never printed). `MEXC_FEE_VERIFY_ROUNDTRIP=0` skips the min market fill.

**GET-only 6/8 bps is not a pass.** `maker_bps` / `taker_bps` are **fill** fields (`makerFee`/`takerFee`/`deals.fee`). Schedule rates go in `detail` as `get_fees=…` only.

## RCA — writes still 500

Every write POST on Pedro’s trade key is `success=false code=500 Internal error` (`create`, `submit`, `change_leverage`). Private GET and HMAC are fine (no 602). Same 500 on `change_leverage` means it is **not** a missing create field or bad BTC_USDT tick.

MEXC maps this to generic 500 (the integration-guide failure example). Named codes would be **406** IP, **506** unknown source, **510** rate, **511/704** no write perm, **6001** trading forbidden.

Likely **account/region OPEN-API write gate**. UI Order Placing ON does not unlock OPEN-API. `contract.mexc.com` POST **403** (host retired 2026-01-19). After spam: **510** — stop.

Script hardening (code-side, may matter once the gate clears; will not invent a WEB/`u_id` session bypass):

- Headers: `ApiKey`, `Request-Time`, `Signature`, `Recv-Window` (seconds, max 60), `Language: en-US`, `source: web` then `OPEN-API` (docs sources APP/WEB/OPEN-API; **506** unknown source).
- Official create body first: `symbol,price,vol,side,type,openType` + `leverage` on open. No request `ts`. No `positionType` on create.
- Optional: `externalOid`, `positionMode`, `reduceOnly` (one-way only).
- Host: `https://api.mexc.com` only for real writes.
- Stop on 510. Rate limit on create is ~4 / 2s.

BTC_USDT: minVol=1, volUnit=1, priceUnit=0.1, contractSize=0.0001.

| Label | Maker | Taker | Use |
| --- | --- | --- | --- |
| GET `tiered_fee_rate/v2` real* | 0.0006 | 0.0008 | schedule only |
| GET `contract/fee_rate` | 0 | 0.0001 | UI-style; ignore for paper |
| API fee note (2026-06-01) | 0.06% | 0.08% | matches tiered_v2 |

## Pedro unlock checklist (same UID as the trade key)

Do **one** `python3 scripts/mexc_fee_verify.py` after each change (`MEXC_FEE_VERIFY_ROUNDTRIP=0` until create works, then allow one min fill). Stop if `rate_510_stop`.

1. **KYC** — required to enable Futures Order Placing ([guide](https://www.mexc.com/api-docs/futures/integration-guide)).
2. **Futures agreement** — Web/App: open Futures, accept risk/futures agreement, place one **manual** BTC_USDT order so the contract account is live.
3. **Main vs sub** — run the script with the key of the UID that holds USDT-M. Sub-account needs its own Futures Order Placing.
4. **New API key** after **2026-03-31** (API Futures launch). Do not only edit a pre-launch key. Profile → **API Management** → Create. Notes required. Tick **Risk Reminders for API Users**.
5. **Futures boxes only** (Spot off, Withdraw off):
   - Account → **View Account Details**
   - Trade → **View Order Details**
   - Trade → **Order Placing** ON  
   If Order Placing is **Not Supported**, writes stay 500 → [API Support](https://t.me/MEXCAPIsupport).
6. **API Trading / OPEN-API toggle** — if the form has a switch separate from Web/App Order Placing, turn **API Trading / Futures API** ON. Web trading ≠ OPEN-API writes.
7. **Trading Pairs → Set** — My API Key → **Trading Pairs** → include **BTC_USDT** futures (or All API futures pairs). A spot-only pair list can block contract writes.
8. **IP whitelist**
   - Empty: any IP, **90-day** expiry (Renew 5 days before).
   - Set: exact **outbound IPv4** of the machine that runs the script (`curl -4 ifconfig.me`). Wrong IP is **406**, not 500 — still fix it.
9. **Position mode** — Futures UI hedge vs one-way = `GET /position/position_mode` (1 hedge, 2 one-way). No open orders when switching.
10. **Region** — Jun 2026 note: API product availability varies by jurisdiction. If the UID is blocked, only Support can lift it.
11. **Host** — `https://api.mexc.com`. Never `contract.mexc.com` for POST.
12. **Pass line** — `success=true` and `cancel_ok` (far_cancel) or `mkt_open_ok` (min fill). Fill bps only when `fees=order_fill` / `fees=fill`. If still `write_gate_500`, paste the one-liner to Support (no keys).

Do **not** use WEB/`u_id` cookie clients. This probe is OPEN-API only.

LIVE H8b stays locked until a true write/fill **and** paper gate + human sign-off.