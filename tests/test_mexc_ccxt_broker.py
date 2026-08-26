"""MexcCcxtBroker — ccxt.mexc only, certifi, no withdraw, dry-run default."""

from crypto_perp_bot.execution.mexc_ccxt import (
    MexcCcxtBroker,
    WithdrawDisabled,
    apply_certifi_ssl,
)
from crypto_perp_bot.execution.mexc_stub import MexcClientStub
from crypto_perp_bot.live.caps import LIVE_CLIENT, LIVE_MAX_LEVERAGE


class FakeExchange:
    def __init__(self) -> None:
        self.created = []
        self.cancelled = []
        self.balance = {"USDT": {"free": 76.0, "used": 0.0, "total": 76.0}}
        self.positions = []
        self.open_orders = []
        self.leverage_calls = []
        self.margin_mode_calls = []

    def create_order(self, symbol, order_type, side, amount, price=None, params=None):
        row = {
            "id": str(len(self.created) + 1),
            "symbol": symbol,
            "type": order_type,
            "side": side,
            "amount": amount,
            "price": price,
            "params": params or {},
        }
        self.created.append(row)
        return row

    def cancel_order(self, order_id, symbol):
        self.cancelled.append((order_id, symbol))
        return {"id": order_id, "symbol": symbol}

    def fetch_balance(self, params=None):
        return self.balance

    def fetch_positions(self, symbols=None):
        return list(self.positions)

    def fetch_open_orders(self, symbol=None):
        return list(self.open_orders)

    def fetch_orders(self, symbol=None, limit=20):
        return list(self.created)

    def fetch_my_trades(self, symbol=None, limit=20):
        return list(getattr(self, "trades", []))[:limit]

    def set_leverage(self, lev, symbol=None, params=None):
        self.leverage_calls.append((lev, symbol, params))
        return {"leverage": lev}

    def set_margin_mode(self, mode, symbol=None, params=None):
        self.margin_mode_calls.append((mode, symbol, params))
        return {"marginMode": mode}

    def fetch_ticker(self, symbol):
        return {"symbol": symbol, "last": 100_000.0}

    def fetch_order_book(self, symbol, limit=20):
        return {"symbol": symbol, "bids": [], "asks": []}


def test_stub_still_blocks_place_order():
    try:
        MexcClientStub().place_order(symbol="BTCUSDT")
        assert False, "stub must raise"
    except RuntimeError as exc:
        assert "DISABLED" in str(exc)


def test_dry_run_never_hits_create_order():
    ex = FakeExchange()
    br = MexcCcxtBroker(
        api_key="k",
        secret="s",
        dry_run=True,
        allow_live_orders=True,
        exchange=ex,
    )
    out = br.place_order(symbol="BTCUSDT", side="buy", type="limit", amount=0.001, price=1)
    assert out["placed"] is False
    assert out["dry_run"] is True
    assert ex.created == []
    assert br.can_place_live() is False


def test_no_keys_watch_only():
    br = MexcCcxtBroker(dry_run=True, allow_live_orders=True)
    assert br.has_keys() is False
    snap = br.fetch_balance()
    assert snap.equity is None
    assert snap.available_margin is None
    assert br.fetch_positions() == []


def test_live_place_uses_ccxt_symbol_and_lev_cap():
    ex = FakeExchange()
    br = MexcCcxtBroker(
        api_key="k",
        secret="s",
        dry_run=False,
        allow_live_orders=True,
        exchange=ex,
    )
    assert br.can_place_live() is True
    assert br.client_name == LIVE_CLIENT
    raw = br.create_order(
        symbol="BTCUSDT",
        side="buy",
        order_type="limit",
        amount=0.002,
        price=100_000.0,
        leverage=3.0,
    )
    assert raw["symbol"] == "BTC/USDT:USDT"
    assert raw["type"] == "limit"
    assert ex.leverage_calls[0][0] == int(LIVE_MAX_LEVERAGE)
    try:
        br.create_order(
            symbol="BTCUSDT",
            side="buy",
            order_type="limit",
            amount=0.002,
            price=100_000.0,
            leverage=5.0,
        )
        assert False, "lev>3 must block"
    except Exception as exc:
        assert "3" in str(exc)


def test_withdraw_and_transfer_never():
    br = MexcCcxtBroker(api_key="k", secret="s", dry_run=False, allow_live_orders=True)
    try:
        br.withdraw(1, "USDT", "addr")
        assert False
    except WithdrawDisabled:
        pass
    try:
        br.transfer(1, "USDT", "spot", "swap")
        assert False
    except WithdrawDisabled:
        pass


def test_flatten_cancels_and_reduce_only(monkeypatch):
    ex = FakeExchange()
    ex.open_orders = [{"id": "99", "symbol": "BTC/USDT:USDT"}]
    ex.positions = [{"contracts": 0.01, "side": "long"}]
    br = MexcCcxtBroker(
        api_key="k", secret="s", dry_run=False, allow_live_orders=True, exchange=ex
    )
    out = br.flatten_market("BTCUSDT")
    assert out["withdraw"] is False
    assert ex.cancelled
    assert ex.created[-1]["params"].get("reduceOnly") is True
    assert ex.created[-1]["side"] == "sell"


def test_certifi_ssl_sets_env():
    ca = apply_certifi_ssl()
    assert ca.endswith(".pem") or "cacert" in ca.lower() or "certifi" in ca.lower()
    import os

    assert os.environ.get("SSL_CERT_FILE") == ca
    assert os.environ.get("REQUESTS_CA_BUNDLE") == ca


def test_open_trades_and_fills_for_ui():
    ex = FakeExchange()
    ex.positions = [
        {
            "symbol": "BTC/USDT:USDT",
            "side": "long",
            "contracts": 0.02,
            "entryPrice": 99_000.0,
            "unrealizedPnl": 4.0,
        }
    ]
    ex.trades = [
        {
            "id": "fill-1",
            "symbol": "BTC/USDT:USDT",
            "side": "buy",
            "price": 99_000.0,
            "amount": 0.02,
            "datetime": "2026-08-23T11:00:00.000Z",
            "info": {"realizedPnl": "-1.25"},
        }
    ]
    br = MexcCcxtBroker(api_key="k", secret="s", dry_run=True, exchange=ex)
    opens = br.open_trades_for_ui()
    assert opens[0]["symbol"] == "BTCUSDT"
    assert opens[0]["upnl"] == 4.0
    assert opens[0]["entry"] == 99_000.0
    fills = br.recent_fills_for_ui()
    assert fills[0]["side"] == "long"
    assert fills[0]["pnl"] == -1.25
    assert fills[0]["id"] == "fill-1"
    assert fills[0]["entry"] == 99_000.0
    assert fills[0]["exit"] == 99_000.0
    assert fills[0]["opened_at"]
    assert fills[0]["closed_at"]


def test_recent_fills_pair_entry_and_exit():
    ex = FakeExchange()
    ex.trades = [
        {
            "id": "ex-2",
            "symbol": "BTC/USDT:USDT",
            "side": "sell",
            "price": 101_000.0,
            "amount": 0.01,
            "datetime": "2026-08-23T12:00:00.000Z",
            "info": {"profit": "12.5"},
        },
        {
            "id": "en-1",
            "symbol": "BTC/USDT:USDT",
            "side": "buy",
            "price": 100_000.0,
            "amount": 0.01,
            "datetime": "2026-08-23T11:00:00.000Z",
        },
    ]
    br = MexcCcxtBroker(api_key="k", secret="s", dry_run=True, exchange=ex)
    fills = br.recent_fills_for_ui()
    assert len(fills) == 1
    row = fills[0]
    assert row["side"] == "long"
    assert row["entry"] == 100_000.0
    assert row["exit"] == 101_000.0
    assert row["pnl"] == 12.5
    assert row["id"] == "ex-2"
    assert "2026-08-23T11:00" in row["opened_at"]
    assert "2026-08-23T12:00" in row["closed_at"]


def test_recent_fills_pair_mexc_numeric_sides():
    ex = FakeExchange()
    ex.trades = [
        {
            "id": "ex-4",
            "symbol": "BTC/USDT:USDT",
            "side": "4",
            "price": 101_000.0,
            "amount": 0.01,
            "datetime": "2026-08-23T12:00:00.000Z",
            "info": {"profit": "9.0"},
        },
        {
            "id": "en-1",
            "symbol": "BTC/USDT:USDT",
            "side": "1",
            "price": 100_000.0,
            "amount": 0.01,
            "datetime": "2026-08-23T11:00:00.000Z",
        },
    ]
    br = MexcCcxtBroker(api_key="k", secret="s", dry_run=True, exchange=ex)
    fills = br.recent_fills_for_ui()
    assert len(fills) == 1
    assert fills[0]["side"] == "long"
    assert fills[0]["entry"] == 100_000.0
    assert fills[0]["exit"] == 101_000.0
    assert fills[0]["id"] == "ex-4"


def test_single_fill_mexc_side_four_is_long():
    ex = FakeExchange()
    ex.trades = [
        {
            "id": "only-4",
            "symbol": "BTC/USDT:USDT",
            "side": "4",
            "price": 100_500.0,
            "amount": 0.01,
            "datetime": "2026-08-23T12:00:00.000Z",
        }
    ]
    br = MexcCcxtBroker(api_key="k", secret="s", dry_run=True, exchange=ex)
    fills = br.recent_fills_for_ui()
    assert fills[0]["side"] == "long"
    assert fills[0]["id"] == "only-4"


def test_fetch_balance_does_not_invent_topup():
    ex = FakeExchange()
    ex.balance = {"USDT": {"free": 76.12, "used": 0.0, "total": 76.12}}
    br = MexcCcxtBroker(api_key="k", secret="s", dry_run=True, exchange=ex)
    snap = br.fetch_balance()
    assert snap.equity == 76.12
    assert snap.available_margin == 76.12
