"""MexcCcxtClient is the live venue wrapper; writes stay locked by default."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from crypto_perp_bot.execution.mexc_ccxt import (
    CONTRACT_AMOUNT,
    LIVE_LOCK_MSG,
    MexcCcxtClient,
    build_mexc_client,
    to_unified_swap,
)
from crypto_perp_bot.execution.mexc_stub import MexcClientStub


def test_unified_symbol_maps_bot_and_venue():
    assert to_unified_swap("BTCUSDT") == "BTC/USDT:USDT"
    assert to_unified_swap("BTC_USDT") == "BTC/USDT:USDT"
    assert to_unified_swap("BTC/USDT:USDT") == "BTC/USDT:USDT"


def test_place_and_cancel_locked_by_default():
    fake = MagicMock()
    client = MexcCcxtClient(exchange=fake, live_locked=True)
    with pytest.raises(RuntimeError, match="LIVE LOCKED"):
        client.place_order(symbol="BTCUSDT", side="buy", type="market", amount=1)
    with pytest.raises(RuntimeError, match="LIVE LOCKED"):
        client.cancel_order("BTCUSDT", "oid")
    fake.create_order.assert_not_called()
    fake.cancel_order.assert_not_called()
    assert LIVE_LOCK_MSG.startswith("LIVE LOCKED")


def test_place_cancel_positions_when_unlocked():
    fake = MagicMock()
    fake.create_order.return_value = {"id": "oid-1"}
    fake.cancel_order.return_value = {"id": "oid-1", "status": "canceled"}
    fake.fetch_positions.return_value = [{"symbol": "BTC/USDT:USDT", "contracts": 0}]
    client = MexcCcxtClient(exchange=fake, live_locked=False)
    placed = client.place_order(
        symbol="BTC_USDT",
        side="buy",
        type="market",
        amount=CONTRACT_AMOUNT,
        leverage=5,
        open_type=1,
    )
    assert placed["id"] == "oid-1"
    args, kwargs = fake.create_order.call_args
    assert args[0] == "BTC/USDT:USDT"
    assert args[1] == "market"
    assert args[2] == "buy"
    assert args[3] == 1
    assert args[4] is None
    assert args[5]["leverage"] == 5
    assert args[5]["openType"] == 1
    cancelled = client.cancel_order("BTCUSDT", "oid-1")
    assert cancelled["status"] == "canceled"
    fake.cancel_order.assert_called_once_with("oid-1", "BTC/USDT:USDT")
    rows = client.get_positions("BTCUSDT")
    assert rows[0]["contracts"] == 0
    fake.fetch_positions.assert_called_once_with(["BTC/USDT:USDT"])


def test_build_mexc_client_paper_is_stub_live_is_locked_ccxt():
    paper = build_mexc_client("paper")
    assert isinstance(paper, MexcClientStub)
    live = build_mexc_client("live", api_key="k", secret="s")
    assert isinstance(live, MexcCcxtClient)
    assert live.live_locked is True
    with pytest.raises(RuntimeError, match="LIVE LOCKED"):
        live.place_order(symbol="BTCUSDT", side="buy")
