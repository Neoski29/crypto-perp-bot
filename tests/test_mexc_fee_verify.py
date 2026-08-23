"""Unit tests for scripts/mexc_fee_verify.py (no live keys, no H8b loop)."""

from __future__ import annotations

import hashlib
import hmac
import importlib.util
import json
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "mexc_fee_verify.py"


def _load():
    spec = importlib.util.spec_from_file_location("mexc_fee_verify", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def fv():
    return _load()


def test_header_documents_sign_algorithm():
    text = SCRIPT.read_text(encoding="utf-8")
    head = "\n".join(text.splitlines()[:9])
    assert "HMAC-SHA256" in head
    assert "accessKey + Request-Time + paramString" in head
    assert "GET/DELETE" in head
    assert "POST" in head
    assert "602" in head


def test_sign_matches_official_java_vector(fv):
    access = "mx-access"
    secret = "mx-secret"
    ts = "1718000000000"
    body = '{"symbol":"BTC_USDT","vol":1}'
    target = access + ts + body
    expect = hmac.new(secret.encode(), target.encode(), hashlib.sha256).hexdigest()
    assert fv.sign_hex(access, secret, ts, body) == expect
    assert fv.sign_target(access, ts, body) == target


def test_get_kv_sorted_omits_null(fv):
    assert fv.kv_param_string({"symbol": "BTC_USDT", "page_num": 1, "skip": None}) == (
        "page_num=1&symbol=BTC_USDT"
    )
    assert fv.kv_param_string(None) == ""
    assert fv.kv_param_string({}) == ""


def test_post_json_is_compact_and_unsigned_path_empty(fv):
    body = {"symbol": "BTC_USDT", "price": 50000, "vol": 1, "side": 1, "type": 1, "openType": 1, "leverage": 5}
    dumped = fv.compact_json(body)
    assert dumped == json.dumps(body, separators=(",", ":"), ensure_ascii=False)
    assert " " not in dumped
    # path params are not part of paramString
    assert fv.kv_param_string(None) == ""


def test_request_headers_keep_openapi_case(fv):
    req = fv._CasedRequest(
        "https://api.mexc.com/api/v1/private/account/asset/USDT",
        method="GET",
        headers={
            "ApiKey": "k",
            "Request-Time": "1",
            "Signature": "sig",
            "Content-Type": "application/json",
        },
    )
    combined = {**req.headers, **req.unredirected_hdrs}
    assert combined.get("ApiKey") == "k"
    assert combined.get("Request-Time") == "1"
    assert combined.get("Signature") == "sig"
    assert "Apikey" not in combined
    assert "Request-time" not in combined


def test_signed_headers_include_language_and_source(fv):
    client = fv.MexcFuturesClient("k", "s")
    headers = client._headers("1", "sig", "application/json")
    assert headers["Language"] == "en-US"
    assert headers["source"] == "web"
    assert headers["Recv-Window"] == str(fv.RECV_WINDOW_S)


def test_form_vs_json_signatures_differ(fv):
    access, secret, ts = "k", "s", "1"
    body = {"symbol": "BTC_USDT", "vol": 1}
    json_sig = fv.sign_hex(access, secret, ts, fv.compact_json(body))
    form_sig = fv.sign_hex(access, secret, ts, fv.kv_param_string(body))
    assert json_sig != form_sig


def test_vol_hard_cap(fv):
    assert fv.cap_vol(99) == 1
    assert fv.cap_vol(1) == 1
    assert fv.VOL_CAP == 1


def test_one_line_format_and_bps(fv):
    line = fv.one_line(
        maker_bps=6.0,
        taker_bps=8.0,
        method="far_cancel",
        success=True,
        detail="ok",
    )
    assert line == (
        "fee_verify maker_bps=6 taker_bps=8 method=far_cancel success=true detail=ok"
    )
    missing = fv.one_line(
        maker_bps=None,
        taker_bps=None,
        method="min_roundtrip",
        success=False,
        detail="fees_missing",
    )
    assert missing.startswith("fee_verify maker_bps=? taker_bps=? method=min_roundtrip")
    assert " success=false " in f" {missing} "


def test_redact_never_leaks_secrets(fv):
    out = fv.redact("key=abcSECRET99 header=abcSECRET99", "abcSECRET99")
    assert "abcSECRET99" not in out
    assert "<redacted>" in out


def test_parse_via_and_ccxt_endpoint_constant(fv):
    assert fv.parse_via([]) == "ccxt"
    assert fv.parse_via(["--via", "ccxt"]) == "ccxt"
    assert fv.parse_via(["--via", "native"]) == "native"
    assert "api.mexc.com/api/v1/private/order/create" in fv.CCXT_HTTP
    assert fv.CCXT_UNIFIED_SYMBOL == "BTC/USDT:USDT"
    assert fv.CCXT_AMOUNT_CONTRACTS == 1.0
    assert fv.CCXT_METHOD == "contractPrivatePostOrderCreate"
    body = fv.plan_body(100000.0, 50000.0)
    assert body["triggerType"] == 2
    assert body["vol"] == 1
    assert any("planorder/place/v2" in p for p in fv.PLAN_PATHS)


def test_missing_env_one_line(fv, monkeypatch, capsys):
    monkeypatch.delenv("MEXC_API_KEY", raising=False)
    monkeypatch.delenv("MEXC_API_SECRET", raising=False)
    rc = fv.main()
    captured = capsys.readouterr()
    assert captured.out.count("\n") == 1
    line = captured.out.strip()
    assert line.startswith("fee_verify ")
    assert "success=false" in line
    assert "missing_env" in line
    assert rc == 1


def test_no_h8b_import_in_script():
    text = SCRIPT.read_text(encoding="utf-8")
    assert "h8b_fib" not in text
    assert "paper_live" not in text
    assert "run_h8b" not in text
    assert "crypto_perp_bot" not in text


def test_bps_from_order_and_rate(fv):
    order = {
        "dealAvgPrice": 100000,
        "dealVol": 1,
        "takerFee": 0.008,  # 0.008 / (100000*1*0.0001) = 0.0008 = 8 bps
        "makerFee": 0,
    }
    maker, taker = fv.bps_from_order(order, 0.0001)
    assert maker is None
    assert taker == pytest.approx(8.0)
    m, t, src = fv.bps_from_fee_rate({"realMakerFee": 0.0006, "realTakerFee": 0.0008})
    assert m == pytest.approx(6.0)
    assert t == pytest.approx(8.0)
    assert src == "tiered_real"


class _FakeHTTP:
    def __init__(self, routes: dict[str, dict]):
        self.routes = routes
        self.posts: list[tuple[str, bytes, str]] = []

    def __call__(self, req, context=None, timeout=15.0):
        url = req.full_url
        method = req.get_method()
        body = req.data or b""
        ctype = req.headers.get("Content-type") or req.headers.get("Content-Type") or ""
        if method == "POST":
            self.posts.append((url, body, ctype))
        payload = None
        for key, value in self.routes.items():
            if key in url:
                payload = value
                break
        if payload is None:
            payload = {"success": False, "code": 404, "message": "no_route"}
        raw = json.dumps(payload).encode()

        class _Resp:
            status = 200

            def read(self):
                return raw

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        return _Resp()


def test_mocked_far_cancel_json_sign(fv, monkeypatch, capsys):
    monkeypatch.setenv("MEXC_API_KEY", "test-key-AAA")
    monkeypatch.setenv("MEXC_API_SECRET", "test-secret-BBB")
    monkeypatch.setenv("MEXC_FEE_VERIFY_ROUNDTRIP", "0")
    routes = {
        "/api/v1/contract/ping": {"success": True, "code": 0, "data": int(1e13)},
        "/api/v1/private/account/asset/USDT": {
            "success": True,
            "code": 0,
            "data": {"currency": "USDT", "availableBalance": 20},
        },
        "/api/v1/private/position/open_positions": {"success": True, "code": 0, "data": []},
        "/api/v1/contract/ticker": {
            "success": True,
            "code": 0,
            "data": {"symbol": "BTC_USDT", "lastPrice": 100000},
        },
        "/api/v1/contract/detail": {
            "success": True,
            "code": 0,
            "data": {"symbol": "BTC_USDT", "contractSize": 0.0001, "priceUnit": 0.5},
        },
        "/api/v1/private/order/create": {
            "success": True,
            "code": 0,
            "data": {"orderId": "oid-1", "ts": 1},
        },
        "/api/v1/private/order/cancel": {"success": True, "code": 0, "data": [{"errorCode": 0}]},
        "/api/v1/private/order/get/oid-1": {
            "success": True,
            "code": 0,
            "data": {"orderId": "oid-1", "makerFee": 0, "takerFee": 0, "dealVol": 0},
        },
        "/api/v1/private/account/tiered_fee_rate/v2": {
            "success": True,
            "code": 0,
            "data": {"realMakerFee": 0.0006, "realTakerFee": 0.0008},
        },
    }
    fake = _FakeHTTP(routes)
    monkeypatch.setattr(fv.urllib.request, "urlopen", fake)
    rc = fv.main(["--via", "native"])
    out = capsys.readouterr().out.strip()
    assert rc == 0
    assert out.startswith("fee_verify maker_bps=? taker_bps=? method=far_cancel success=true")
    assert "cancel_ok" in out
    assert "writes_ok_no_fill_bps" in out
    assert "test-key-AAA" not in out
    assert "test-secret-BBB" not in out
    # official POST: JSON body signed (create uses json variant)
    create_posts = [p for p in fake.posts if "order/create" in p[0]]
    assert create_posts
    raw_body = create_posts[0][1]
    assert raw_body.startswith(b"{")
    payload = json.loads(raw_body)
    assert payload["vol"] == 1
    assert payload["leverage"] == 5
    assert payload["openType"] == 1
    assert payload["side"] == 1
    assert payload["price"] == 50000


def test_decode_http_403_is_not_602(fv):
    payload = fv._decode_http(403, b"<html>denied</html>")
    assert fv._is_403(payload)
    assert not fv._is_602(payload)
    assert not fv._ok(payload)
    assert payload["code"] == 403


def test_is_500_internal_error(fv):
    payload = {"success": False, "code": 500, "message": "Internal error"}
    assert fv._is_500(payload)
    assert not fv._is_602(payload)
    assert fv._code(payload) == "500"


def test_official_create_body_has_docs_required_not_ts_or_position_type(fv):
    body = fv.official_create_body(50000.1, 1, 1, 1)
    for key in fv.OFFICIAL_CREATE_REQUIRED:
        assert key in body
    assert body["leverage"] == 5
    assert "ts" not in body
    assert "positionType" not in body


def test_is_510_stops_retries(fv, monkeypatch):
    seen = []

    def fake_post(self, path, body, *, variant="json"):
        seen.append(1)
        return {"success": False, "code": 510, "message": "Requests are too frequent"}

    monkeypatch.setattr(fv.MexcFuturesClient, "private_post", fake_post)
    monkeypatch.setattr(fv, "get_order_external", lambda *_a, **_k: None)
    client = fv.MexcFuturesClient("k", "s")
    out = fv.create_limit(client, 50000, 1, 1)
    assert fv._is_510(out)
    assert len(seen) == 1


def test_order_body_variants_include_workarounds(fv):
    labeled = fv.order_body_variants(50000.0, 1, 1, 1, account_pos_mode=2)
    names = [name for name, _ in labeled]
    assert "base" in names
    assert "price_str" in names
    assert "ext_oid" in names
    assert "pos_hedge" in names
    assert "pos_oneway" in names
    assert "pos_acct+ext" in names
    bodies = {name: body for name, body in labeled}
    assert isinstance(bodies["price_str"]["price"], str)
    assert "externalOid" in bodies["ext_oid"]
    assert bodies["pos_hedge"]["positionMode"] == 1
    assert bodies["pos_acct+ext"]["positionMode"] == 2
    assert bodies["oneway+reduceOnly_false"]["reduceOnly"] is False
    assert "ts" not in bodies["base"]
    assert "positionType" not in bodies["base"]


def test_place_order_walks_500_then_price_str(fv, monkeypatch):
    def fake_post(self, path, body, *, variant="json"):
        if isinstance(body, dict) and isinstance(body.get("price"), str):
            return {"success": True, "code": 0, "data": {"orderId": "ok-str"}}
        return {"success": False, "code": 500, "message": "Internal error"}

    monkeypatch.setattr(fv.MexcFuturesClient, "private_post", fake_post)
    monkeypatch.setattr(fv, "get_order_external", lambda *_a, **_k: None)
    client = fv.MexcFuturesClient("k", "s")
    out = fv.create_limit(client, 50000, 1, 1)
    assert fv._ok(out)
    assert client.last_create_label == "price_str"
    assert extract_order_id_ok(fv, out) == "ok-str"


def extract_order_id_ok(fv, payload):
    return fv.extract_order_id(payload)


def test_verify_500_reports_fee_rate_and_legacy_403(fv, monkeypatch, capsys):
    monkeypatch.setenv("MEXC_API_KEY", "test-key-AAA")
    monkeypatch.setenv("MEXC_API_SECRET", "test-secret-BBB")
    monkeypatch.setenv("MEXC_FEE_VERIFY_ROUNDTRIP", "0")

    def fake_open(req, context=None, timeout=15.0):
        url = req.full_url
        method = req.get_method()
        if "contract.mexc.com" in url and method == "POST":
            payload = {"success": False, "code": 403, "message": "HTTP 403"}
        elif "/api/v1/contract/ping" in url:
            payload = {"success": True, "code": 0, "data": int(1e13)}
        elif "/account/asset/USDT" in url:
            payload = {"success": True, "code": 0, "data": {"availableBalance": 20}}
        elif "open_positions" in url:
            payload = {"success": True, "code": 0, "data": []}
        elif "/contract/ticker" in url:
            payload = {"success": True, "code": 0, "data": {"lastPrice": 100000}}
        elif "/contract/detail" in url:
            payload = {
                "success": True,
                "code": 0,
                "data": {"symbol": "BTC_USDT", "contractSize": 0.0001, "priceUnit": 0.5},
            }
        elif "position_mode" in url:
            payload = {"success": True, "code": 0, "data": 1}
        elif "change_leverage" in url:
            payload = {"success": True, "code": 0}
        elif "tiered_fee_rate" in url:
            payload = {
                "success": True,
                "code": 0,
                "data": {"realMakerFee": 0.0006, "realTakerFee": 0.0008},
            }
        elif method == "POST" and ("/order/create" in url or "/order/submit" in url):
            payload = {"success": False, "code": 500, "message": "Internal error"}
        else:
            payload = {"success": False, "code": 404, "message": "no_route"}
        raw = json.dumps(payload).encode()

        class _Resp:
            status = 200

            def read(self):
                return raw

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        return _Resp()

    monkeypatch.setattr(fv.urllib.request, "urlopen", fake_open)
    rc = fv.main(["--via", "native"])
    out = capsys.readouterr().out.strip()
    assert rc == 1
    assert out.startswith("fee_verify maker_bps=? taker_bps=? method=far_cancel success=false")
    assert "create_fail:500" in out
    assert "native_hmac_500" in out
    assert "not_region_gate" in out
    assert "native_hmac=diagnostic_only" in out
    assert "fill_bps=need_write" in out
    assert "get_fees=" in out
    assert "test-key-AAA" not in out
    assert "test-secret-BBB" not in out


def test_post_retries_form_after_json_602(fv, monkeypatch):
    monkeypatch.setenv("MEXC_API_KEY", "k")
    monkeypatch.setenv("MEXC_API_SECRET", "s")
    seen: list[str] = []

    def fake_post(self, path, body, *, variant="json"):
        seen.append(variant)
        if variant == "json":
            return {"success": False, "code": 602, "message": "Confirming signature failed"}
        return {"success": True, "code": 0, "data": {"orderId": "x"}}

    client = fv.MexcFuturesClient("k", "s")
    monkeypatch.setattr(fv.MexcFuturesClient, "private_post", fake_post)
    payload, variant = client.post_retry_602("/api/v1/private/order/create", {"vol": 1})
    assert variant == "form"
    assert fv._ok(payload)
    assert seen == ["json", "form"]


def test_ccxt_create_uses_one_contract_not_btc(fv, monkeypatch):
    calls = []

    class _Ex:
        def create_order(self, symbol, typ, side, amount, price, params):
            calls.append((symbol, typ, side, amount, price, params))
            return {"id": "ccxt-oid"}

        def cancel_order(self, oid, symbol):
            return {"id": oid}

    monkeypatch.setattr(fv, "_ccxt_exchange", lambda *_a, **_k: _Ex())
    payload, note = fv.ccxt_create_and_cancel("k", "s", 50000.0, 0.0001)
    assert fv._ok(payload)
    assert note == "ccxt_create"
    assert payload["data"]["orderId"] == "ccxt-oid"
    assert calls[0][0] == "BTC/USDT:USDT"
    assert calls[0][3] == 1.0
    assert calls[0][5] == {"leverage": 5, "openType": 1}


def test_default_via_is_ccxt_not_native(fv, monkeypatch, capsys):
    monkeypatch.setenv("MEXC_API_KEY", "test-key-AAA")
    monkeypatch.setenv("MEXC_API_SECRET", "test-secret-BBB")
    monkeypatch.setenv("MEXC_FEE_VERIFY_ROUNDTRIP", "0")

    def fake_open(req, context=None, timeout=15.0):
        url = req.full_url
        if "/api/v1/contract/ping" in url:
            payload = {"success": True, "code": 0, "data": int(1e13)}
        elif "/account/asset/USDT" in url:
            payload = {"success": True, "code": 0, "data": {"availableBalance": 20}}
        elif "open_positions" in url:
            payload = {"success": True, "code": 0, "data": []}
        elif "/contract/ticker" in url:
            payload = {"success": True, "code": 0, "data": {"lastPrice": 100000}}
        elif "/contract/detail" in url:
            payload = {
                "success": True,
                "code": 0,
                "data": {"symbol": "BTC_USDT", "contractSize": 0.0001, "priceUnit": 0.5},
            }
        elif "position_mode" in url:
            payload = {"success": True, "code": 0, "data": 1}
        else:
            payload = {"success": False, "code": 404, "message": "no_route"}
        raw = json.dumps(payload).encode()

        class _Resp:
            status = 200

            def read(self):
                return raw

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        return _Resp()

    monkeypatch.setattr(fv.urllib.request, "urlopen", fake_open)
    rc = fv.main()
    out = capsys.readouterr().out.strip()
    assert rc == 1
    assert "via=ccxt" in out
    assert "live_client=ccxt" in out
    assert "ccxt_missing" in out or "ccxt_not_installed" in out
    assert "test-key-AAA" not in out
