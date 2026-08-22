"""Universe gates: spread, depth, volume; starter preference; BTC+ETH fallback."""

from crypto_perp_bot.market_data.feed import (
    PaperFeed,
    passes_universe_gates,
    select_universe,
)
from crypto_perp_bot.models import OrderBookSnapshot


def test_passes_gates_ok():
    book = OrderBookSnapshot(
        symbol="BTCUSDT",
        bid=100.0,
        ask=100.02,  # 2 bps
        bid_depth_10bps_usd=80_000,
        ask_depth_10bps_usd=80_000,
        volume_24h_usd=1e9,
    )
    ok, reason = passes_universe_gates(book)
    assert ok, reason


def test_fails_spread_gate():
    book = OrderBookSnapshot(
        symbol="ALTUSDT",
        bid=10.0,
        ask=10.01,  # 10 bps
        bid_depth_10bps_usd=80_000,
        ask_depth_10bps_usd=80_000,
        volume_24h_usd=1e9,
    )
    ok, reason = passes_universe_gates(book)
    assert not ok
    assert "spread" in reason


def test_fails_depth_gate():
    book = OrderBookSnapshot(
        symbol="ALTUSDT",
        bid=10.0,
        ask=10.001,
        bid_depth_10bps_usd=1_000,
        ask_depth_10bps_usd=1_000,
        volume_24h_usd=1e9,
    )
    ok, reason = passes_universe_gates(book)
    assert not ok
    assert "depth" in reason


def test_select_prefers_starters_early():
    feed = PaperFeed(seed=1)
    uni = select_universe(feed, closed_trade_count=0, implement_gates=True)
    assert all(s in ("BTCUSDT", "ETHUSDT", "SOLUSDT") for s in uni)
    assert "BTCUSDT" in uni or "ETHUSDT" in uni


def test_fallback_btc_eth_when_gates_disabled():
    feed = PaperFeed()
    uni = select_universe(feed, implement_gates=False)
    assert uni == ["BTCUSDT", "ETHUSDT"]
