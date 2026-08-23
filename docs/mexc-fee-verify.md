# MEXC futures fee-verify (LIVE strategy LOCKED)

`scripts/mexc_fee_verify.py` is a **fee-verify-only** OPEN-API probe. It does not start H8b, does not run a live loop, and caps size at **vol=1**.

```bash
python3 scripts/mexc_fee_verify.py
# stdout: one line
# fee_verify maker_bps=? taker_bps=? method=far_cancel|min_roundtrip success=true/false detail=...
```

Requires `MEXC_API_KEY` + `MEXC_API_SECRET` (never printed). Optional: `MEXC_FEE_VERIFY_ROUNDTRIP=0` skips the min market open+close.

## Signature (working)

HMAC-SHA256 of `accessKey + Request-Time + paramString` (hex). GET/DELETE: sorted `k=v`. POST: exact compact JSON body. Headers: `ApiKey`, `Request-Time`, `Signature`. Path params unsigned. **602** = retry form-kv. **500** is not a signature failure.

## Findings (api.mexc.com / contract.mexc.com)

| Result | Meaning |
| --- | --- |
| Private GET asset / positions / ticker | Works. Sign is valid. |
| POST `/api/v1/private/order/create` and `/order/submit` on **api.mexc.com** | `success=false code=500 message=Internal error` for BTC_USDT limit vol=1, isolated lev5 open long, **far and near** price. |
| POST on **contract.mexc.com** | HTTP **403** (legacy host blocked). Do not treat as 602. |
| 500 after body workarounds | Venue/account/API-trading restriction (MEXC has long returned generic 500 / “API futures not active” on place). Not a kv/JSON sign bug. |

Workarounds the script tries on **500** (stops on first success or a non-500 business error):

- unique `externalOid`, then GET `/order/external/{symbol}/{externalOid}` in case the 500 hid a fill
- `price` as string (and all-numeric-as-string)
- `positionMode` 1 (hedge) and 2 (one-way); also the account’s GET `/position/position_mode` when readable
- POST `/position/change_leverage` isolated long lev5 before create
- `type=2` post-only
- both `/order/create` and `/order/submit`
- one legacy `contract.mexc.com` POST to record 403

If create stays 500, the script still GETs `/account/tiered_fee_rate/v2` and may print those bps with `success=false` and `venue_500_not_602` in `detail`.

Official 500 text: retry after checking whether the order already exists; contact MEXC API support if it persists. Paper H8b remains the live path.