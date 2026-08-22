"""Unit tests for ema_macd_rsi_4h_confluence helpers."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from crypto_perp_bot.models import (
    Candle,
    IntentAction,
    OrderBookSnapshot,
    Position,
    PositionLeg,
    Side,
)
from crypto_perp_bot.strategy_adapter.ema_macd_rsi_4h_confluence import (
    EmaMacdRsi4hConfluence,
    ema_cross_against,
    long_confluence,
    short_confluence,
    stop_beyond_extreme,
    stop_distance_px,
)
from crypto_perp_bot.strategy_adapter.features import macd_histogram

UTC = timezone.utc


def _ts(i: int) -> datetime:
    return datetime(2026, 1, 1, 0, 0, tzinfo=UTC) + timedelta(minutes=5 * i)


def _c(i: int, o, h, l, c, v=1000.0) -> Candle:
    return Candle(symbol="BTCUSDT", ts=_ts(i), open=o, high=h, low=l, close=c, volume=v)


def _book(mid: float, ts=None) -> OrderBookSnapshot:
    half = mid * 0.00005
    return OrderBookSnapshot(
        symbol="BTCUSDT",
        bid=mid - half,
        ask=mid + half,
        bid_depth_10bps_usd=200_000.0,
        ask_depth_10bps_usd=200_000.0,
        volume_24h_usd=5e9,
        funding_rate=0.0,
        ts=ts or _ts(50),
    )


def test_stop_cap_1_5pct():
    assert abs(stop_distance_px(10.0, 100.0) - 1.5) < 1e-12
    assert abs(stop_distance_px(0.5, 100.0) - 1.0) < 1e-12  # 2*0.5


def test_stop_beyond_extreme():
    sig = _c(1, 100, 102, 99, 101)
    stop, dist = stop_beyond_extreme(Side.LONG, sig, 10.0)
    # 0.015 * 101 = 1.515
    assert abs(dist - 1.515) < 1e-9
    assert abs(stop - (99.0 - dist)) < 1e-12
    stop_s, _ = stop_beyond_extreme(Side.SHORT, sig, 10.0)
    assert abs(stop_s - (102.0 + dist)) < 1e-12


def test_long_short_confluence_gates():
    assert long_confluence(110, 100, 1.0, 55.0)
    assert not long_confluence(90, 100, 1.0, 55.0)  # ema wrong
    assert not long_confluence(110, 100, -1.0, 55.0)  # macd
    assert not long_confluence(110, 100, 1.0, 40.0)  # rsi low
    assert not long_confluence(110, 100, 1.0, 75.0)  # rsi high
    assert short_confluence(90, 100, -1.0, 40.0)
    assert not short_confluence(110, 100, -1.0, 40.0)
    assert not short_confluence(90, 100, 1.0, 40.0)
    assert not short_confluence(90, 100, -1.0, 60.0)


def test_ema_cross_against():
    assert ema_cross_against(Side.LONG, 90.0, 100.0)
    assert not ema_cross_against(Side.LONG, 110.0, 100.0)
    assert ema_cross_against(Side.SHORT, 110.0, 100.0)
    assert not ema_cross_against(Side.SHORT, 90.0, 100.0)


def test_macd_histogram_runs():
    # trending up series → positive-ish hist eventually
    xs = [100.0 + i * 0.5 for i in range(80)]
    h = macd_histogram(xs)
    assert isinstance(h, float)


def test_take_profit_2r_and_ema_exit():
    strat = EmaMacdRsi4hConfluence()
    entry = 100.0
    stop = 98.0
    pos = Position(
        symbol="BTCUSDT",
        side=Side.LONG,
        leverage=3.0,
        legs=[PositionLeg(entry_price=entry, size=0.1, stop_price=stop)],
    )
    strat._live["BTCUSDT"] = {
        "entry": entry,
        "side": Side.LONG,
        "effective_stop": stop,
        "stop_distance": 2.0,
        "take_profit": 104.0,
        "atr_4h": 1.0,
        "original_size_usd": 200.0,
    }
    intents = strat._manage_open(
        symbol="BTCUSDT",
        book=_book(104.0),
        position=pos,
        bars_4h=[_c(i, 100, 101, 99, 100) for i in range(10)],
        at_4h_close=False,
        bar_5m_ts=_ts(100),
    )
    assert len(intents) == 1
    assert intents[0].action == IntentAction.CLOSE
    assert intents[0].meta["reason"] == "take_profit_2r"
