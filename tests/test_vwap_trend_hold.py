"""Tests for vwap_trend_hold."""

from __future__ import annotations

from datetime import datetime, timezone

from crypto_perp_bot.models import (
    Candle,
    IntentAction,
    OrderBookSnapshot,
    Position,
    PositionLeg,
    Side,
)
from crypto_perp_bot.strategy_adapter import build_strategy
from crypto_perp_bot.strategy_adapter.vwap_funding import be_plus_fees_stop
from crypto_perp_bot.strategy_adapter.vwap_trend_hold import (
    VwapTrendHold,
    long_pullback_vwap,
    short_pullback_vwap,
    stop_distance_px,
    within_10bps,
)

UTC = timezone.utc


def _ts(i: int) -> datetime:
    return datetime(2026, 6, 1, 12, 0, tzinfo=UTC).replace(
        minute=(i * 5) % 60, hour=12 + (i * 5) // 60
    )


def _c(i: int, o, h, l, c, v=1000.0) -> Candle:
    return Candle(symbol="BTCUSDT", ts=_ts(i), open=o, high=h, low=l, close=c, volume=v)


def _book(mid: float) -> OrderBookSnapshot:
    half = mid * 0.00005
    return OrderBookSnapshot(
        symbol="BTCUSDT",
        bid=mid - half,
        ask=mid + half,
        bid_depth_10bps_usd=200_000.0,
        ask_depth_10bps_usd=200_000.0,
        volume_24h_usd=5e9,
        funding_rate=0.0,
        ts=_ts(0),
    )


def test_within_10bps():
    assert within_10bps(100.05, 100.0) is True  # 5 bps
    assert within_10bps(100.12, 100.0) is False  # 12 bps


def test_long_pullback():
    # low at VWAP, close above
    sig = _c(1, 100.1, 100.3, 100.0, 100.2, v=2000)
    assert long_pullback_vwap(sig, 100.0) is True
    # close still below
    sig2 = _c(1, 100.1, 100.1, 99.95, 99.98, v=2000)
    assert long_pullback_vwap(sig2, 100.0) is False


def test_short_pullback():
    sig = _c(1, 99.9, 100.0, 99.7, 99.8, v=2000)
    assert short_pullback_vwap(sig, 100.0) is True


def test_stop_cap_0_7pct():
    assert abs(stop_distance_px(10.0, 100.0) - 0.7) < 1e-12


def test_be_at_1r_and_2r_exit():
    strat = VwapTrendHold(taker_fee=0.0008)
    entry = 100.0
    stop = 99.0
    pos = Position(
        symbol="BTCUSDT",
        side=Side.LONG,
        leverage=3.0,
        legs=[PositionLeg(entry_price=entry, size=0.1, stop_price=stop)],
    )
    strat._live["BTCUSDT"] = {
        "bars_open": 0,
        "stop_distance": 1.0,
        "entry": entry,
        "side": Side.LONG,
        "effective_stop": stop,
        "take_profit": 102.0,
        "reached_1r": False,
        "original_size_usd": 200.0,
    }
    intents = strat._manage_open(
        symbol="BTCUSDT",
        book=_book(101.0),
        position=pos,
        bar_ts=_ts(10),
        vwap=99.0,
        signal_close=101.0,
    )
    assert intents == []
    assert strat._live["BTCUSDT"]["reached_1r"] is True
    be = be_plus_fees_stop(Side.LONG, entry, 0.0008)
    assert abs(strat._live["BTCUSDT"]["effective_stop"] - be) < 1e-12

    intents = strat._manage_open(
        symbol="BTCUSDT",
        book=_book(102.0),
        position=pos,
        bar_ts=_ts(11),
        vwap=99.0,
        signal_close=102.0,
    )
    assert len(intents) == 1
    assert intents[0].meta["reason"] == "take_profit_2r"


def test_vwap_exit():
    strat = VwapTrendHold()
    entry = 100.0
    stop = 99.0
    pos = Position(
        symbol="BTCUSDT",
        side=Side.LONG,
        leverage=3.0,
        legs=[PositionLeg(entry_price=entry, size=0.1, stop_price=stop)],
    )
    strat._live["BTCUSDT"] = {
        "bars_open": 1,
        "stop_distance": 1.0,
        "entry": entry,
        "side": Side.LONG,
        "effective_stop": stop,
        "take_profit": 102.0,
        "reached_1r": False,
        "original_size_usd": 200.0,
    }
    # mark still above stop, but 5m close < VWAP
    intents = strat._manage_open(
        symbol="BTCUSDT",
        book=_book(100.2),
        position=pos,
        bar_ts=_ts(12),
        vwap=100.5,
        signal_close=100.2,
    )
    assert len(intents) == 1
    assert intents[0].meta["reason"] == "vwap_exit"


def test_registry():
    s = build_strategy(
        "vwap_trend_hold", risk_pct=0.02, leverage=3.0, allow_hybrid_add=False
    )
    assert s.name == "vwap_trend_hold"
    assert s.allow_hybrid_add is False
