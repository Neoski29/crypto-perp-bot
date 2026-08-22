"""Tests for htf_trend_pullback trend/pullback helpers + BE at 1R."""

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
from crypto_perp_bot.strategy_adapter.features import ema, ema_series
from crypto_perp_bot.strategy_adapter.htf_trend_pullback import (
    HtfTrendPullback,
    long_pullback,
    long_signal,
    short_pullback,
    short_signal,
    stop_beyond_extreme,
    stop_distance_px,
    trend_long_15m,
    trend_short_15m,
)
from crypto_perp_bot.strategy_adapter.vwap_funding import be_plus_fees_stop

UTC = timezone.utc


def _ts(i: int) -> datetime:
    return datetime(2026, 6, 1, 0, 0, tzinfo=UTC) + timedelta(minutes=5 * i)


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


def test_ema_helper_basic():
    xs = [float(i) for i in range(1, 21)]
    e = ema(xs, 10)
    series = ema_series(xs, 10)
    assert e > 0 and abs(e - series[-1]) < 1e-12
    assert series[8] == 0.0  # before seed completes
    assert series[9] > 0


def test_trend_long_short_slope_and_close():
    assert trend_long_15m(110.0, ema50_now=105.0, ema50_prev=100.0)
    assert not trend_long_15m(104.0, ema50_now=105.0, ema50_prev=100.0)  # close below
    assert not trend_long_15m(110.0, ema50_now=99.0, ema50_prev=100.0)  # slope down
    assert trend_short_15m(90.0, ema50_now=95.0, ema50_prev=100.0)
    assert not trend_short_15m(96.0, ema50_now=95.0, ema50_prev=100.0)


def test_long_pullback_touch_or_reclaim():
    prior = _c(0, 100, 100.5, 99.0, 99.5)
    signal = _c(1, 99.5, 101.0, 99.4, 100.8)
    # prior.low ≤ EMA20 ≤ signal.close
    assert long_pullback(prior, signal, 99.5)
    # signal.low ≤ EMA20 and close > EMA20
    assert long_pullback(prior, signal, 99.6)
    # miss
    assert not long_pullback(prior, signal, 102.0)


def test_short_pullback_mirror():
    prior = _c(0, 100, 101.0, 99.5, 100.5)
    signal = _c(1, 100.5, 100.8, 98.5, 98.8)
    assert short_pullback(prior, signal, 100.0)
    assert short_pullback(prior, signal, 100.2)
    assert not short_pullback(prior, signal, 97.0)


def test_long_short_signal_gates():
    prior = _c(0, 100, 100.5, 99.0, 99.5, v=1000)
    signal = _c(1, 99.5, 101.5, 99.4, 101.2, v=2000)
    assert long_signal(
        prior, signal, 100.0, trend_ok=True, vol_sma=1000.0, atr=1.0
    )
    assert not long_signal(
        prior, signal, 100.0, trend_ok=False, vol_sma=1000.0, atr=1.0
    )
    assert not long_signal(
        prior, signal, 100.0, trend_ok=True, vol_sma=1000.0, atr=0.01
    )
    prior_s = _c(0, 100, 101.0, 99.5, 100.5, v=1000)
    signal_s = _c(1, 100.5, 100.6, 98.5, 98.8, v=2000)
    assert short_signal(
        prior_s, signal_s, 100.0, trend_ok=True, vol_sma=1000.0, atr=1.0
    )


def test_stop_cap_0_7pct():
    # atr large → cap at 0.7% of 100 = 0.7
    assert abs(stop_distance_px(10.0, 100.0) - 0.7) < 1e-12
    sig = _c(1, 100, 102, 99, 101, v=2000)
    stop, dist = stop_beyond_extreme(Side.LONG, sig, 10.0)
    assert abs(dist - 0.707) < 1e-9  # 0.7% of close 101
    assert abs(stop - (99.0 - dist)) < 1e-12


def test_be_at_1r():
    strat = HtfTrendPullback(taker_fee=0.0008)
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
    # mark at +1R → manage sets BE+fees, no close yet
    intents = strat._manage_open(
        symbol="BTCUSDT", book=_book(101.0), position=pos, bar_ts=_ts(100)
    )
    assert intents == []
    assert strat._live["BTCUSDT"]["reached_1r"] is True
    be = be_plus_fees_stop(Side.LONG, entry, 0.0008)
    assert abs(strat._live["BTCUSDT"]["effective_stop"] - be) < 1e-12

    # mark at +2R → take_profit_2r
    intents = strat._manage_open(
        symbol="BTCUSDT", book=_book(102.0), position=pos, bar_ts=_ts(101)
    )
    assert len(intents) == 1
    assert intents[0].action == IntentAction.CLOSE
    assert intents[0].meta["reason"] == "take_profit_2r"
