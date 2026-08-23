#!/usr/bin/env python3
"""MEXC Futures OPEN-API fee verify. LIVE strategy LOCKED — fee-verify only.

Sign (OPEN-API): HMAC-SHA256(secret, accessKey + Request-Time + paramString) hexdigest.
GET/DELETE: paramString = sorted key=value joined by & (drop nulls; snake_case query).
POST: paramString = exact body bytes as UTF-8 (official: compact JSON, no key sort).
Headers: ApiKey, Request-Time (ms), Signature, Recv-Window (sec), Language, source.
Path params unsigned. Empty query/body => "". 602=form-kv; 500=write gate (not re-sign); 510=stop.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

# --- hard caps / venue (no H8b loop) ---
SYMBOL = "BTC_USDT"
CURRENCY = "USDT"
VOL_CAP = 1
LEVERAGE = 5
OPEN_ISOLATED = 1
SIDE_OPEN_LONG = 1
SIDE_OPEN_SHORT = 3
SIDE_CLOSE_LONG = 4
TYPE_LIMIT = 1
TYPE_MARKET = 5
RECV_WINDOW_S = 20
HOST_API = "https://api.mexc.com"
HOST_LEGACY = "https://contract.mexc.com"
HOSTS = (HOST_API, HOST_LEGACY)
CREATE_PATHS = ("/api/v1/private/order/create", "/api/v1/private/order/submit")
POS_MODE_HEDGE = 1
POS_MODE_ONEWAY = 2
# Official POST /order/create required: symbol, price, vol, side, type, openType.
# leverage required when opening. Not request fields: ts (response only), positionType
# (change_leverage only). reduceOnly optional, one-way only.
OFFICIAL_CREATE_REQUIRED = ("symbol", "price", "vol", "side", "type", "openType")

# POST sign/body variants for 602 "Confirming signature failed"
POST_VARIANTS = ("json", "form")
# Docs request sources: APP / WEB / OPEN-API. 506 = unknown source.
# Language defaults to Chinese if omitted.
HEADER_PROFILES: tuple[dict[str, str], ...] = (
    {"source": "web", "Language": "en-US"},
    {"source": "OPEN-API", "Language": "en-US"},
    {"Language": "en-US"},
)


class _CasedRequest(urllib.request.Request):
    """Keep ApiKey / Request-Time / Signature casing (urllib .capitalize() would break some gateways)."""

    def add_header(self, key: str, val: str) -> None:
        self.unredirected_hdrs[key] = val
        self.headers[key] = val

    def add_unredirected_header(self, key: str, val: str) -> None:
        self.unredirected_hdrs[key] = val


def _ssl_context() -> ssl.SSLContext:
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:  # noqa: BLE001 — stdlib fallback
        return ssl.create_default_context()


def hmac_sha256_hex(secret: str, message: str) -> str:
    return hmac.new(
        secret.encode("utf-8"), message.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def compact_json(obj: Any) -> str:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)


def kv_param_string(params: dict[str, Any] | None) -> str:
    if not params:
        return ""
    parts: list[str] = []
    for key in sorted(params):
        val = params[key]
        if val is None:
            continue
        parts.append(f"{key}={val}")
    return "&".join(parts)


def sign_target(access_key: str, timestamp_ms: str, param_string: str) -> str:
    return access_key + timestamp_ms + param_string


def sign_hex(access_key: str, secret: str, timestamp_ms: str, param_string: str) -> str:
    return hmac_sha256_hex(secret, sign_target(access_key, timestamp_ms, param_string))


def redact(text: str, *secrets: str) -> str:
    out = str(text).replace("\n", " ").replace("\r", " ")
    for secret in secrets:
        if secret:
            out = out.replace(secret, "<redacted>")
    return out[:360]


def fmt_bps(value: float | None) -> str:
    if value is None:
        return "?"
    text = f"{float(value):.4f}".rstrip("0").rstrip(".")
    return text if text else "0"


def one_line(
    *,
    maker_bps: float | None,
    taker_bps: float | None,
    method: str,
    success: bool,
    detail: str,
) -> str:
    ok = "true" if success else "false"
    return (
        f"fee_verify maker_bps={fmt_bps(maker_bps)} taker_bps={fmt_bps(taker_bps)} "
        f"method={method} success={ok} detail={detail}"
    )


def emit(line: str) -> int:
    sys.stdout.write(line + "\n")
    sys.stdout.flush()
    return 0 if " success=true " in f" {line} " else 1


def cap_vol(vol: int | float) -> int:
    v = int(vol)
    if v < 1:
        v = 1
    return min(v, VOL_CAP)


def rate_to_bps(rate: Any) -> float | None:
    if rate is None or rate == "":
        return None
    try:
        return float(rate) * 10_000.0
    except (TypeError, ValueError):
        return None


def fee_over_notional_bps(fee: Any, price: Any, vol: Any, contract_size: float) -> float | None:
    try:
        fee_f = float(fee)
        px = float(price)
        qty = float(vol)
    except (TypeError, ValueError):
        return None
    notional = abs(px * qty * contract_size)
    if notional <= 0:
        return None
    return (abs(fee_f) / notional) * 10_000.0


def load_keys() -> tuple[str, str] | None:
    key = (os.environ.get("MEXC_API_KEY") or "").strip()
    secret = (os.environ.get("MEXC_API_SECRET") or "").strip()
    if not key or not secret:
        return None
    return key, secret


def json_loads(raw: bytes | str) -> Any:
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    return json.loads(raw) if raw else None


class MexcFuturesClient:
    """Signed OPEN-API client. Never logs key/secret."""

    def __init__(self, access_key: str, secret: str) -> None:
        self.access_key = access_key
        self.secret = secret
        self.host = HOSTS[0]
        self.time_offset_ms = 0
        self.last_post_variant = "json"
        self.last_create_path = CREATE_PATHS[0]
        self.last_create_label = "base"
        self.last_create_tries = 0
        self.last_header_profile = "web+en"
        self.extra_headers: dict[str, str] = dict(HEADER_PROFILES[0])
        self._ctx = _ssl_context()

    def _now_ms(self) -> str:
        return str(int(time.time() * 1000) + self.time_offset_ms)

    def _headers(self, timestamp_ms: str, signature: str, content_type: str) -> dict[str, str]:
        headers = {
            "ApiKey": self.access_key,
            "Request-Time": timestamp_ms,
            "Signature": signature,
            "Content-Type": content_type,
            "Recv-Window": str(RECV_WINDOW_S),
            "Language": "en-US",
            "User-Agent": "crypto-perp-bot-fee-verify/1",
        }
        headers.update(self.extra_headers)
        return headers

    def _open(self, req: urllib.request.Request, timeout: float = 15.0) -> tuple[int, bytes]:
        try:
            with urllib.request.urlopen(req, context=self._ctx, timeout=timeout) as resp:
                return int(resp.status), resp.read()
        except urllib.error.HTTPError as exc:
            body = exc.read() if exc.fp else b""
            return int(exc.code), body

    def public_get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        qs = urllib.parse.urlencode(params or {})
        url = self.host + path + (("?" + qs) if qs else "")
        req = _CasedRequest(
            url,
            method="GET",
            headers={"User-Agent": "crypto-perp-bot-fee-verify/1"},
        )
        status, raw = self._open(req)
        try:
            payload = json_loads(raw)
        except json.JSONDecodeError:
            raise RuntimeError(f"public_http_{status}") from None
        return payload

    def private_get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        param_string = kv_param_string(params)
        qs = urllib.parse.urlencode(params or {})
        url = self.host + path + (("?" + qs) if qs else "")
        ts = self._now_ms()
        sig = sign_hex(self.access_key, self.secret, ts, param_string)
        req = _CasedRequest(
            url,
            method="GET",
            headers=self._headers(ts, sig, "application/json"),
        )
        status, raw = self._open(req)
        try:
            payload = json_loads(raw)
        except json.JSONDecodeError:
            raise RuntimeError(f"private_get_http_{status}") from None
        return payload

    def private_post(
        self,
        path: str,
        body: Any,
        *,
        variant: str = "json",
    ) -> Any:
        ts = self._now_ms()
        if variant == "form":
            if not isinstance(body, dict):
                # cancel list: send as form orderIds=a,b
                if isinstance(body, list):
                    form = {"orderIds": ",".join(str(x) for x in body)}
                else:
                    form = {"payload": compact_json(body)}
            else:
                form = {k: v for k, v in body.items() if v is not None}
            param_string = kv_param_string(form)
            data = urllib.parse.urlencode(form).encode("utf-8")
            content_type = "application/x-www-form-urlencoded"
        else:
            param_string = compact_json(body)
            data = param_string.encode("utf-8")
            content_type = "application/json"
        sig = sign_hex(self.access_key, self.secret, ts, param_string)
        req = _CasedRequest(
            self.host + path,
            data=data,
            method="POST",
            headers=self._headers(ts, sig, content_type),
        )
        status, raw = self._open(req)
        return _decode_http(status, raw, self.access_key, self.secret)

    def post_retry_602(self, path: str, body: Any) -> tuple[Any, str]:
        last: Any = None
        last_variant = "json"
        for variant in POST_VARIANTS:
            last_variant = variant
            last = self.private_post(path, body, variant=variant)
            if _ok(last) or not _is_602(last):
                self.last_post_variant = variant
                return last, variant
        self.last_post_variant = last_variant
        return last, last_variant


def _ok(payload: Any) -> bool:
    if not isinstance(payload, dict):
        return False
    if payload.get("success") is True:
        return True
    code = payload.get("code")
    return code in (0, "0") and payload.get("data") is not None


def _code(payload: Any) -> str:
    if not isinstance(payload, dict):
        return "?"
    return str(payload.get("code") if payload.get("code") not in (None, "") else "?")


def _is_602(payload: Any) -> bool:
    if not isinstance(payload, dict):
        return False
    msg = str(payload.get("message") or payload.get("msg") or "").lower()
    return _code(payload) == "602" or "signature" in msg


def _is_500(payload: Any) -> bool:
    if not isinstance(payload, dict):
        return False
    msg = str(payload.get("message") or payload.get("msg") or "").lower()
    return _code(payload) == "500" or "internal error" in msg


def _is_403(payload: Any) -> bool:
    if not isinstance(payload, dict):
        return False
    msg = str(payload.get("message") or payload.get("msg") or "").lower()
    return _code(payload) == "403" or "http 403" in msg or "forbidden" in msg


def _is_510(payload: Any) -> bool:
    if not isinstance(payload, dict):
        return False
    msg = str(payload.get("message") or payload.get("msg") or "").lower()
    return _code(payload) == "510" or "too frequent" in msg or "rate" in msg and "510" in _code(payload)


def _msg(payload: Any) -> str:
    if not isinstance(payload, dict):
        return "bad_payload"
    return str(payload.get("message") or payload.get("msg") or payload.get("code") or "error")


def _data(payload: Any) -> Any:
    if isinstance(payload, dict):
        return payload.get("data")
    return None


def _decode_http(status: int, raw: bytes, *secrets: str) -> Any:
    try:
        payload = json_loads(raw)
    except json.JSONDecodeError:
        snippet = redact(raw[:80].decode("utf-8", "replace"), *secrets)
        return {"success": False, "code": status, "message": f"HTTP {status} {snippet}"}
    if payload is None:
        return {"success": False, "code": status, "message": f"HTTP {status} empty"}
    if isinstance(payload, dict):
        return payload
    return {"success": False, "code": status, "message": "non_object", "data": payload}


def price_str(price: float) -> str:
    return str(json_num(price))


def new_external_oid(seq: int) -> str:
    return f"fv{int(time.time() * 1000) % 10**11}{seq}"


def official_create_body(
    price: float, vol: int, side: int, order_type: int
) -> dict[str, Any]:
    """Docs-required create fields + leverage (required when opening a position)."""
    body = {
        "symbol": SYMBOL,
        "price": json_num(price),
        "vol": cap_vol(vol),
        "leverage": LEVERAGE,
        "side": side,
        "type": order_type,
        "openType": OPEN_ISOLATED,
    }
    missing = [k for k in OFFICIAL_CREATE_REQUIRED if k not in body]
    if missing:
        raise RuntimeError(f"missing_create_fields:{missing}")
    return body


def order_body_variants(
    price: float,
    vol: int,
    side: int,
    order_type: int,
    *,
    account_pos_mode: int | None = None,
) -> list[tuple[str, dict[str, Any]]]:
    """Official create body plus optional-doc workarounds. No ts / positionType on create."""
    base = official_create_body(price, vol, side, order_type)
    opening = side in (SIDE_OPEN_LONG, SIDE_OPEN_SHORT)
    out: list[tuple[str, dict[str, Any]]] = [
        ("base", dict(base)),
        ("price_str", {**base, "price": price_str(price)}),
        ("ext_oid", {**base, "externalOid": new_external_oid(1)}),
        ("price_str+ext", {**base, "price": price_str(price), "externalOid": new_external_oid(2)}),
        ("pos_hedge", {**base, "positionMode": POS_MODE_HEDGE}),
        ("pos_oneway", {**base, "positionMode": POS_MODE_ONEWAY}),
        (
            "price_str+ext+pos_hedge",
            {
                **base,
                "price": price_str(price),
                "externalOid": new_external_oid(3),
                "positionMode": POS_MODE_HEDGE,
            },
        ),
        (
            "price_str+ext+pos_oneway",
            {
                **base,
                "price": price_str(price),
                "externalOid": new_external_oid(4),
                "positionMode": POS_MODE_ONEWAY,
            },
        ),
        (
            "all_str+ext",
            {
                "symbol": SYMBOL,
                "price": price_str(price),
                "vol": str(base["vol"]),
                "leverage": str(LEVERAGE),
                "side": str(side),
                "type": str(order_type),
                "openType": str(OPEN_ISOLATED),
                "externalOid": new_external_oid(5),
            },
        ),
        (
            "post_only+price_str+ext",
            {**base, "type": 2, "price": price_str(price), "externalOid": new_external_oid(6)},
        ),
        (
            "oneway+reduceOnly_false",
            {
                **base,
                "positionMode": POS_MODE_ONEWAY,
                "reduceOnly": False,
                "externalOid": new_external_oid(8),
            },
        ),
    ]
    if opening is False:
        out.append(
            (
                "oneway+reduceOnly_true",
                {
                    **base,
                    "positionMode": POS_MODE_ONEWAY,
                    "reduceOnly": True,
                    "externalOid": new_external_oid(9),
                },
            )
        )
    if account_pos_mode in (POS_MODE_HEDGE, POS_MODE_ONEWAY):
        out.insert(
            1,
            (
                "pos_acct+ext",
                {
                    **base,
                    "positionMode": account_pos_mode,
                    "externalOid": new_external_oid(7),
                },
            ),
        )
    return out


def sync_host(client: MexcFuturesClient) -> str:
    last_err = "no_host"
    for host in HOSTS:
        client.host = host
        try:
            ping = client.public_get("/api/v1/contract/ping")
        except Exception as exc:  # noqa: BLE001
            last_err = redact(repr(exc), client.access_key, client.secret)
            continue
        data = _data(ping)
        try:
            server_ms = int(data)
            client.time_offset_ms = server_ms - int(time.time() * 1000)
            return host
        except (TypeError, ValueError):
            last_err = "bad_ping"
            continue
    raise RuntimeError(f"ping_fail:{last_err}")


def last_price(client: MexcFuturesClient) -> float:
    ticker = client.public_get("/api/v1/contract/ticker", {"symbol": SYMBOL})
    data = _data(ticker)
    row: Any = data
    if isinstance(data, list):
        row = data[0] if data else {}
    if not isinstance(row, dict):
        raise RuntimeError("ticker_bad")
    for key in ("lastPrice", "last", "fairPrice"):
        if row.get(key) not in (None, ""):
            return float(row[key])
    raise RuntimeError("ticker_no_last")


def contract_meta(client: MexcFuturesClient) -> tuple[float, float]:
    detail = client.public_get("/api/v1/contract/detail", {"symbol": SYMBOL})
    data = _data(detail)
    row: Any = data
    if isinstance(data, list):
        for item in data:
            if isinstance(item, dict) and item.get("symbol") == SYMBOL:
                row = item
                break
        else:
            row = data[0] if data else {}
    if not isinstance(row, dict):
        return 0.0001, 0.1
    size = float(row.get("contractSize") or 0.0001)
    unit = float(row.get("priceUnit") or 0.1)
    return size, unit


def quantize_price(price: float, unit: float) -> float:
    if unit <= 0:
        unit = 0.1
    stepped = round(price / unit) * unit
    text = f"{stepped:.8f}".rstrip("0").rstrip(".")
    return float(text) if text else 0.0


def json_num(value: float) -> int | float:
    if abs(value - round(value)) < 1e-12:
        return int(round(value))
    return value


def asset_usdt(client: MexcFuturesClient) -> dict[str, Any]:
    payload = client.private_get(f"/api/v1/private/account/asset/{CURRENCY}")
    if not _ok(payload):
        raise RuntimeError(f"asset:{_msg(payload)}")
    data = _data(payload)
    return data if isinstance(data, dict) else {}


def open_positions(client: MexcFuturesClient) -> list[dict[str, Any]]:
    payload = client.private_get("/api/v1/private/position/open_positions", {"symbol": SYMBOL})
    if not _ok(payload):
        # some accounts return empty data with success
        if _is_602(payload):
            raise RuntimeError(f"positions_602:{_msg(payload)}")
        data = _data(payload)
        if data in (None, [], {}):
            return []
        raise RuntimeError(f"positions:{_msg(payload)}")
    data = _data(payload)
    if data is None:
        return []
    if isinstance(data, list):
        return [p for p in data if isinstance(p, dict)]
    if isinstance(data, dict):
        return [data]
    return []


def is_flat(positions: list[dict[str, Any]]) -> bool:
    for pos in positions:
        try:
            hold = float(pos.get("holdVol") or pos.get("vol") or 0)
        except (TypeError, ValueError):
            hold = 0.0
        if abs(hold) > 0:
            return False
    return True


def extract_order_id(payload: Any) -> str | None:
    data = _data(payload)
    if data is None:
        return None
    if isinstance(data, (str, int)):
        return str(data)
    if isinstance(data, dict):
        oid = data.get("orderId") or data.get("order_id")
        return str(oid) if oid not in (None, "") else None
    return None


def account_position_mode(client: MexcFuturesClient) -> int | None:
    payload = client.private_get("/api/v1/private/position/position_mode")
    data = _data(payload)
    if data in (POS_MODE_HEDGE, POS_MODE_ONEWAY, "1", "2"):
        return int(data)
    if isinstance(data, dict) and data.get("positionMode") in (1, 2, "1", "2"):
        return int(data["positionMode"])
    if isinstance(data, list):
        for row in data:
            if isinstance(row, dict) and row.get("positionMode") in (1, 2, "1", "2"):
                return int(row["positionMode"])
    return None


def maybe_change_leverage(client: MexcFuturesClient) -> str:
    body = {
        "symbol": SYMBOL,
        "leverage": LEVERAGE,
        "openType": OPEN_ISOLATED,
        "positionType": 1,
    }
    payload, _ = client.post_retry_602("/api/v1/private/position/change_leverage", body)
    return f"lev5={_code(payload)}"


def get_order_external(client: MexcFuturesClient, external_oid: str) -> dict[str, Any] | None:
    payload = client.private_get(f"/api/v1/private/order/external/{SYMBOL}/{external_oid}")
    data = _data(payload)
    return data if isinstance(data, dict) and data.get("orderId") not in (None, "") else None


def place_order(
    client: MexcFuturesClient,
    price: float,
    vol: int,
    side: int,
    order_type: int,
    *,
    account_pos_mode: int | None = None,
) -> Any:
    last: Any = None
    tries = 0
    official = official_create_body(price, vol, side, order_type)
    # Header profiles first (506 unknown source / Language) — one official body.
    for extra in HEADER_PROFILES:
        client.extra_headers = dict(extra)
        client.last_header_profile = "+".join(sorted(extra)) or "bare"
        tries += 1
        payload, _ = client.post_retry_602(CREATE_PATHS[0], official)
        last = payload
        client.last_create_path = CREATE_PATHS[0]
        client.last_create_label = f"official+{client.last_header_profile}"
        client.last_create_tries = tries
        if _ok(payload):
            return payload
        if _is_510(payload):
            return payload
        if not (_is_500(payload) or _is_602(payload)):
            return payload
    client.extra_headers = dict(HEADER_PROFILES[0])
    client.last_header_profile = "web+en"
    for path in CREATE_PATHS:
        for label, body in order_body_variants(
            price, vol, side, order_type, account_pos_mode=account_pos_mode
        ):
            if label == "base":
                continue
            tries += 1
            payload, _variant = client.post_retry_602(path, body)
            last = payload
            client.last_create_path = path
            client.last_create_label = label
            client.last_create_tries = tries
            if _ok(payload):
                return payload
            ext = body.get("externalOid") if isinstance(body, dict) else None
            if ext:
                found = get_order_external(client, str(ext))
                if found:
                    return {"success": True, "code": 0, "data": found}
            if _is_510(payload):
                return payload
            if _is_403(payload):
                break
            if not (_is_500(payload) or _is_602(payload)):
                return payload
    return last


def create_limit(
    client: MexcFuturesClient,
    price: float,
    vol: int,
    side: int,
    *,
    account_pos_mode: int | None = None,
) -> Any:
    return place_order(
        client, price, vol, side, TYPE_LIMIT, account_pos_mode=account_pos_mode
    )


def probe_legacy_create(client: MexcFuturesClient, price: float) -> str:
    saved = client.host
    client.host = HOST_LEGACY
    try:
        body = {
            "symbol": SYMBOL,
            "price": json_num(price),
            "vol": cap_vol(VOL_CAP),
            "leverage": LEVERAGE,
            "side": SIDE_OPEN_LONG,
            "type": TYPE_LIMIT,
            "openType": OPEN_ISOLATED,
        }
        payload = client.private_post("/api/v1/private/order/create", body, variant="json")
        return f"legacy_post={_code(payload)}:{_msg(payload)}"
    except Exception as exc:  # noqa: BLE001
        return f"legacy_post=exc:{type(exc).__name__}"
    finally:
        client.host = saved


def cancel_order(client: MexcFuturesClient, order_id: str) -> Any:
    # Official cancel body is a JSON list of ids (ccxt / contract_v1).
    payload, _ = client.post_retry_602("/api/v1/private/order/cancel", [order_id])
    if _ok(payload) or not _is_602(payload):
        return payload
    return client.post_retry_602(
        "/api/v1/private/order/cancel", {"orderIds": [order_id]}
    )[0]


def get_order(client: MexcFuturesClient, order_id: str) -> dict[str, Any]:
    payload = client.private_get(f"/api/v1/private/order/get/{order_id}")
    data = _data(payload)
    return data if isinstance(data, dict) else {}


def fee_rate(client: MexcFuturesClient) -> dict[str, Any]:
    for path in (
        "/api/v1/private/account/tiered_fee_rate/v2",
        "/api/v1/private/account/tiered_fee_rate",
        "/api/v1/private/account/contract/fee_rate",
    ):
        payload = client.private_get(path, {"symbol": SYMBOL})
        data = _data(payload)
        if _ok(payload) and isinstance(data, dict):
            return data
        if _ok(payload) and isinstance(data, list):
            for row in data:
                if isinstance(row, dict) and row.get("symbol") in (SYMBOL, None, ""):
                    return row
    return {}


def bps_from_fee_rate(row: dict[str, Any]) -> tuple[float | None, float | None, str]:
    maker = rate_to_bps(row.get("realMakerFee"))
    taker = rate_to_bps(row.get("realTakerFee"))
    src = "tiered_real"
    if maker is None:
        maker = rate_to_bps(row.get("makerFeeRate"))
        if maker is not None:
            src = "contract_fee_rate"
    if taker is None:
        taker = rate_to_bps(row.get("takerFeeRate"))
    if maker is None:
        maker = rate_to_bps(row.get("originalMakerFee"))
        src = "tiered_original"
    if taker is None:
        taker = rate_to_bps(row.get("originalTakerFee"))
    tiers = row.get("tieredFeeRates")
    if (maker is None or taker is None or (maker == 0 and taker == 0)) and isinstance(tiers, list):
        deal = float(row.get("tieredDealAmount") or row.get("dealAmount") or 0)
        for tier in tiers:
            if not isinstance(tier, dict):
                continue
            lo = float(tier.get("minTieredDealAmount") or 0)
            hi = tier.get("maxTieredDealAmount")
            hi_f = float(hi) if hi not in (None, "") else float("inf")
            if lo <= deal <= hi_f:
                maker = rate_to_bps(tier.get("realMakerFee") if tier.get("realMakerFee") not in (None, "") else tier.get("makerFeeRate"))
                taker = rate_to_bps(tier.get("realTakerFee") if tier.get("realTakerFee") not in (None, "") else tier.get("takerFeeRate"))
                src = "tiered_band"
                break
    return maker, taker, src


def bps_from_order(
    order: dict[str, Any], contract_size: float
) -> tuple[float | None, float | None]:
    px = order.get("dealAvgPrice") or order.get("price")
    vol = order.get("dealVol") or order.get("vol")
    maker = None
    taker = None
    if order.get("makerFee") not in (None, "", 0, 0.0, "0"):
        maker = fee_over_notional_bps(order.get("makerFee"), px, vol, contract_size)
    if order.get("takerFee") not in (None, "", 0, 0.0, "0"):
        taker = fee_over_notional_bps(order.get("takerFee"), px, vol, contract_size)
    return maker, taker


def bps_from_deals(
    client: MexcFuturesClient, order_id: str, contract_size: float
) -> tuple[float | None, float | None]:
    payload = client.private_get(
        "/api/v1/private/order/list/order_deals",
        {"symbol": SYMBOL, "page_num": 1, "page_size": 20},
    )
    data = _data(payload)
    rows = data if isinstance(data, list) else []
    maker = None
    taker = None
    for row in rows:
        if not isinstance(row, dict):
            continue
        if str(row.get("orderId")) != str(order_id):
            continue
        bps = fee_over_notional_bps(
            row.get("fee"), row.get("price"), row.get("vol"), contract_size
        )
        if bps is None:
            continue
        if row.get("isTaker") is False:
            maker = bps
        else:
            taker = bps
    return maker, taker


def market_open_close(
    client: MexcFuturesClient,
    last: float,
    vol: int,
    *,
    account_pos_mode: int | None = None,
) -> tuple[Any, Any]:
    opened = place_order(
        client, last, vol, SIDE_OPEN_LONG, TYPE_MARKET, account_pos_mode=account_pos_mode
    )
    closed = None
    if _ok(opened):
        closed = place_order(
            client,
            last,
            vol,
            SIDE_CLOSE_LONG,
            TYPE_MARKET,
            account_pos_mode=account_pos_mode,
        )
        if not _ok(closed):
            try:
                client.post_retry_602("/api/v1/private/position/close_all", {"symbol": SYMBOL})
            except Exception:  # noqa: BLE001 — best-effort flatten
                pass
    return opened, closed


def allow_roundtrip() -> bool:
    flag = (os.environ.get("MEXC_FEE_VERIFY_ROUNDTRIP") or "1").strip().lower()
    return flag not in {"0", "false", "no", "off"}


def verify() -> str:
    keys = load_keys()
    if keys is None:
        return one_line(
            maker_bps=None,
            taker_bps=None,
            method="far_cancel",
            success=False,
            detail="missing_env_MEXC_API_KEY_or_MEXC_API_SECRET",
        )
    access_key, secret = keys
    client = MexcFuturesClient(access_key, secret)
    method = "far_cancel"
    notes: list[str] = []
    maker_bps: float | None = None
    taker_bps: float | None = None
    try:
        host = sync_host(client)
        notes.append("host=" + host.replace("https://", ""))
        usdt = asset_usdt(client)
        avail = usdt.get("availableBalance")
        notes.append(f"asset_ok avail={avail}")
        positions = open_positions(client)
        flat = is_flat(positions)
        notes.append("flat" if flat else f"not_flat n={len(positions)}")
        last = last_price(client)
        size, unit = contract_meta(client)
        far_px = quantize_price(last * 0.5, unit)
        if far_px <= 0:
            raise RuntimeError("bad_far_price")
        notes.append(f"ticker={last}")
        pos_mode = account_position_mode(client)
        if pos_mode is not None:
            notes.append(f"posMode={pos_mode}")
        notes.append(maybe_change_leverage(client))
        created = create_limit(
            client, far_px, VOL_CAP, SIDE_OPEN_LONG, account_pos_mode=pos_mode
        )
        if not _ok(created):
            rates = fee_rate(client)
            _gm, _gt, r_src = bps_from_fee_rate(rates) if rates else (None, None, "none")
            fail = f"create_fail:{_code(created)}:{_msg(created)}"
            extra = [
                fail,
                f"hdr={client.last_header_profile}",
                f"last={client.last_create_label}",
                f"tries={client.last_create_tries}",
                f"path={client.last_create_path.split('/')[-1]}",
                f"var={client.last_post_variant}",
            ]
            if _is_510(created):
                extra.append("rate_510_stop")
            elif _is_500(created):
                extra.append("write_gate_500")
                extra.append(probe_legacy_create(client, far_px))
            if rates:
                extra.append(f"get_fees={r_src}")
            extra.append("fill_bps=need_write")
            return one_line(
                maker_bps=None,
                taker_bps=None,
                method=method,
                success=False,
                detail=redact(",".join(notes + extra), access_key, secret),
            )
        order_id = extract_order_id(created)
        notes.append(f"create_ok var={client.last_post_variant}")
        if not order_id:
            return one_line(
                maker_bps=None,
                taker_bps=None,
                method=method,
                success=False,
                detail=redact(",".join(notes + ["no_order_id"]), access_key, secret),
            )
        cancelled = cancel_order(client, order_id)
        if not _ok(cancelled):
            return one_line(
                maker_bps=None,
                taker_bps=None,
                method=method,
                success=False,
                detail=redact(
                    ",".join(notes + [f"cancel_fail:{_msg(cancelled)}"]),
                    access_key,
                    secret,
                ),
            )
        notes.append("cancel_ok")
        order = get_order(client, order_id)
        maker_bps, taker_bps = bps_from_order(order, size)
        if maker_bps is None and taker_bps is None:
            notes.append("fill_bps=none_far")
        else:
            notes.append("fees=order_fill")

        need_rt = (maker_bps is None or taker_bps is None) and allow_roundtrip() and flat
        if need_rt:
            method = "min_roundtrip"
            opened, closed = market_open_close(
                client, last, VOL_CAP, account_pos_mode=pos_mode
            )
            if not _ok(opened):
                notes.append(f"mkt_open_fail:{_msg(opened)}")
            else:
                oid = extract_order_id(opened)
                notes.append("mkt_open_ok")
                if oid:
                    d_maker, d_taker = bps_from_deals(client, oid, size)
                    filled = get_order(client, oid)
                    f_maker, f_taker = bps_from_order(filled, size)
                    if d_taker is not None:
                        taker_bps = d_taker
                    elif f_taker is not None:
                        taker_bps = f_taker
                    if d_maker is not None:
                        maker_bps = d_maker
                    elif f_maker is not None:
                        maker_bps = f_maker
                if not _ok(closed):
                    notes.append(f"mkt_close_fail:{_msg(closed)}")
                else:
                    notes.append("mkt_close_ok")
                    cid = extract_order_id(closed)
                    if cid:
                        d_maker, d_taker = bps_from_deals(client, cid, size)
                        filled = get_order(client, cid)
                        f_maker, f_taker = bps_from_order(filled, size)
                        if taker_bps is None:
                            taker_bps = d_taker if d_taker is not None else f_taker
                        if maker_bps is None:
                            maker_bps = d_maker if d_maker is not None else f_maker
            if maker_bps is not None or taker_bps is not None:
                notes.append("fees=fill")

        writes_ok = bool(order_id)
        fill_ok = maker_bps is not None or taker_bps is not None
        success = writes_ok
        if writes_ok and not fill_ok:
            notes.append("writes_ok_no_fill_bps")
        return one_line(
            maker_bps=maker_bps,
            taker_bps=taker_bps,
            method=method,
            success=success,
            detail=redact(",".join(notes), access_key, secret),
        )
    except Exception as exc:  # noqa: BLE001 — single-line result
        return one_line(
            maker_bps=maker_bps,
            taker_bps=taker_bps,
            method=method,
            success=False,
            detail=redact(",".join(notes + [f"exc:{type(exc).__name__}:{exc}"]), access_key, secret),
        )


def main() -> int:
    return emit(verify())


if __name__ == "__main__":
    raise SystemExit(main())
