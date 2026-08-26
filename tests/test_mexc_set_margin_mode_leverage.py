"""Dry live-place path: setMarginMode must carry leverage. No keys, no orders.

Toronto ran H8b live with last_gate APPROVED full 2% but entries=0, because the
place path died on `mexc setMarginMode() requires a leverage parameter`.

These tests drive a REAL ccxt.mexc instance offline: markets are injected with
set_markets() and the only two network-bound calls (the change_leverage POST and
create_order) are replaced with capturing stubs. Nothing else is faked, so
ccxt's own argument validation is what accepts or rejects our call shape.
"""

from __future__ import annotations

import tempfile
from datetime import datetime, timezone

import pytest

from crypto_perp_bot.execution.mexc_ccxt import LiveOrderBlocked, MexcCcxtBroker
from crypto_perp_bot.live.caps import LIVE_MARGIN_MODE, LIVE_MAX_LEVERAGE
from crypto_perp_bot.models import Side

ccxt = pytest.importorskip("ccxt")

UTC = timezone.utc
BASE = datetime(2026, 8, 23, 12, 0, tzinfo=UTC)

LIVE_ERROR = "setMarginMode() requires a leverage parameter"

MARKET = {
    "id": "BTC_USDT",
    "symbol": "BTC/USDT:USDT",
    "base": "BTC",
    "quote": "USDT",
    "settle": "USDT",
    "baseId": "BTC",
    "quoteId": "USDT",
    "settleId": "USDT",
    "type": "swap",
    "spot": False,
    "swap": True,
    "future": False,
    "option": False,
    "contract": True,
    "linear": True,
    "inverse": False,
    "active": True,
    "contractSize": 0.0001,
    "precision": {"amount": 0.0001, "price": 0.1},
    "limits": {"amount": {"min": 0.0001}, "price": {}, "cost": {}},
    "info": {},
}


class RecordingMexc:
    """Real ccxt.mexc with the two network calls swapped for recorders."""

    def __init__(self) -> None:
        self.exchange = ccxt.mexc()
        self.exchange.set_markets([dict(MARKET)])
        self.change_leverage: list[dict] = []
        self.created: list[dict] = []
        self.margin_mode_params: list[dict] = []

        real_set_margin_mode = self.exchange.set_margin_mode

        def set_margin_mode(mode, symbol=None, params={}):
            self.margin_mode_params.append({"mode": mode, "symbol": symbol, **dict(params)})
            return real_set_margin_mode(mode, symbol, params)

        def change_leverage_post(request, params=None):
            self.change_leverage.append(dict(request))
            # The body MEXC actually returns, per the ccxt.mexc docstring.
            return {"success": True, "code": "0"}

        def create_order(symbol, order_type, side, amount, price=None, params=None):
            row = {
                "id": str(len(self.created) + 1),
                "symbol": symbol,
                "type": order_type,
                "side": side,
                "amount": amount,
                "price": price,
                "params": dict(params or {}),
            }
            self.created.append(row)
            return row

        self.exchange.set_margin_mode = set_margin_mode
        self.exchange.contractPrivatePostPositionChangeLeverage = change_leverage_post
        self.exchange.create_order = create_order

    def fetch_balance(self, params=None):
        return {"USDT": {"free": 1076.0, "used": 0.0, "total": 1076.0}}

    def fetch_positions(self, symbols=None):
        return []

    def fetch_open_orders(self, symbol=None):
        return []

    def __getattr__(self, name):
        return getattr(self.exchange, name)


def _broker(ex) -> MexcCcxtBroker:
    return MexcCcxtBroker(
        api_key="k", secret="s", dry_run=False, allow_live_orders=True, exchange=ex
    )


def test_real_ccxt_mexc_still_rejects_the_old_call_shape():
    """The pre-fix calls are what Toronto ran. Both blow up before create_order."""
    ex = ccxt.mexc()
    ex.set_markets([dict(MARKET)])
    ex.contractPrivatePostPositionChangeLeverage = lambda request, params=None: []

    with pytest.raises(ccxt.ArgumentsRequired) as no_lev:
        ex.set_margin_mode(LIVE_MARGIN_MODE, "BTC/USDT:USDT")
    assert LIVE_ERROR in str(no_lev.value)

    # ...and the setLeverage call right behind it was equally wrong.
    with pytest.raises(ccxt.ArgumentsRequired) as bad_lev:
        ex.set_leverage(3, "BTC/USDT:USDT", {"marginMode": LIVE_MARGIN_MODE})
    assert "setLeverage() requires" in str(bad_lev.value)


def test_dry_place_path_reaches_create_order_without_the_leverage_error():
    ex = RecordingMexc()
    order = _broker(ex).create_order(
        symbol="BTCUSDT",
        side="buy",
        order_type="limit",
        amount=0.0322,
        price=100_000.0,
        leverage=LIVE_MAX_LEVERAGE,
    )

    # setMarginMode was reached WITH leverage, isolated, capped at 3x.
    assert ex.margin_mode_params, "setMarginMode was never called"
    call = ex.margin_mode_params[0]
    assert call["mode"] == LIVE_MARGIN_MODE == "isolated"
    assert call["leverage"] == 3
    assert call["leverage"] <= LIVE_MAX_LEVERAGE

    # ccxt turned that into the change_leverage POST: openType 1 == isolated.
    assert ex.change_leverage[0] == {
        "leverage": 3,
        "openType": 1,
        "symbol": "BTC_USDT",
        "positionType": 1,
    }

    # create_order is reached, on the unified symbol, still isolated.
    assert ex.created, "create_order was never reached"
    assert order["symbol"] == "BTC/USDT:USDT"
    assert order["type"] == "limit"
    assert order["params"]["marginMode"] == "isolated"


def test_ccxt_success_body_parse_bug_does_not_block_the_order():
    """ccxt.mexc parses MEXC's `{success, code}` body as a list and raises KeyError.

    That happens after the venue accepted the change, so the order must proceed.
    """
    ex = RecordingMexc()
    with pytest.raises(KeyError):
        ex.exchange.set_margin_mode(LIVE_MARGIN_MODE, "BTC/USDT:USDT", {"leverage": 3})
    ex.change_leverage.clear()
    ex.margin_mode_params.clear()

    _broker(ex).create_order(
        symbol="BTCUSDT", side="buy", order_type="limit", amount=0.0322, price=100_000.0
    )
    assert ex.created
    # Both setMarginMode and setLeverage issued the POST; neither aborted the place.
    assert len(ex.change_leverage) == 2
    assert all(r["openType"] == 1 and r["leverage"] == 3 for r in ex.change_leverage)


def test_short_entry_sets_short_position_type():
    ex = RecordingMexc()
    _broker(ex).create_order(
        symbol="BTCUSDT", side="sell", order_type="limit", amount=0.0322, price=100_000.0
    )
    assert ex.margin_mode_params[0]["direction"] == "short"
    assert ex.change_leverage[0]["positionType"] == 2
    assert ex.created[0]["side"] == "sell"


def test_leverage_cap_and_isolated_are_unchanged():
    ex = RecordingMexc()
    br = _broker(ex)
    with pytest.raises(LiveOrderBlocked):
        br.create_order(
            symbol="BTCUSDT",
            side="buy",
            order_type="limit",
            amount=0.0322,
            price=100_000.0,
            leverage=5.0,
        )
    assert ex.created == []
    assert ex.change_leverage == []

    out = br.ensure_isolated_leverage("BTCUSDT", 10.0)
    assert out["leverage"] == 3
    assert out["marginMode"] == "isolated"
    assert all(r["leverage"] <= 3 for r in ex.change_leverage)


def test_reduce_only_close_does_not_touch_leverage():
    """MEXC rejects a leverage change while the position is open."""
    ex = RecordingMexc()
    _broker(ex).create_order(
        symbol="BTCUSDT",
        side="sell",
        order_type="market",
        amount=0.0322,
        reduce_only=True,
    )
    assert ex.change_leverage == []
    assert ex.created[0]["params"]["reduceOnly"] is True


def test_h8b_live_place_path_end_to_end_on_real_ccxt_mexc():
    """The actual Toronto path: approved full-2% gate -> broker -> create_order."""
    from crypto_perp_bot.live.runner import H8bLiveSession, reset_live_session_for_tests
    from tests.test_h8b_live_runner import _settings

    with tempfile.TemporaryDirectory() as td:
        ex = RecordingMexc()
        reset_live_session_for_tests()
        sess = H8bLiveSession(
            settings=_settings(td),
            broker=_broker(ex),
            fetch_public=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no net")),
            allow_live_orders=True,
            dry_run=False,
        )
        sess.strategy._pending["BTCUSDT"] = {
            "side": Side.LONG,
            "fib618": 100_000.0,
            "fib786": 98_000.0,
            "stop_distance": 2000.0,
            "take_profit": 105_000.0,
            "signal_ts": BASE,
            "day": BASE.date(),
            "expected_edge_bps": 500.0,
        }
        sess.live_equity = 1076.0
        sess.available_margin = 1076.0

        out = sess._maybe_place_from_pending()

        assert out["placed"] is True
        assert out["status"] == "approved"
        assert sess.live_entries_today == 1
        assert ex.margin_mode_params[0]["leverage"] == 3
        assert ex.change_leverage[0]["openType"] == 1
        assert ex.created[0]["symbol"] == "BTC/USDT:USDT"
        assert LIVE_ERROR not in str(sess.last_error or "")
