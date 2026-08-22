"""Tests for vwap_bounce_vol exact entry/stop/time-stop rules."""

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
from crypto_perp_bot.strategy_adapter.vwap_bounce_vol import (
    VwapBounceVol,
    close_in_lower_30,
    close_in_upper_30,
    long_signal,
    short_signal,
    stop_beyond_extreme,
    stop_distance_px,
)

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


def test_close_range_30pct():
    bar = _c(0, 100, 110, 100, 107.0)
    assert close_in_upper_30(bar)
    assert not close_in_upper_30(_c(0, 100, 110, 100, 106.9))
    assert close_in_lower_30(_c(0, 100, 110, 100, 103.0))


def test_stop_beyond_extreme_long_short():
    sig = _c(1, 100, 102, 99, 101, v=2000)
    atr = 1.0  # min(1.0, 0.6%*101=0.606) → 0.606
    stop, dist = stop_beyond_extreme(Side.LONG, sig, atr)
    assert abs(dist - 0.606) < 1e-12
    assert abs(stop - (99.0 - 0.606)) < 1e-12
    stop_s, _ = stop_beyond_extreme(Side.SHORT, sig, atr)
    assert abs(stop_s - (102.0 + 0.606)) < 1e-12
    _, dist2 = stop_beyond_extreme(Side.LONG, sig, 0.4)
    assert abs(dist2 - 0.4) < 1e-12


def test_stop_distance_caps_at_0_6pct():
    assert abs(stop_distance_px(10.0, 100.0) - 0.6) < 1e-12


def test_long_signal_all_gates():
    prior = _c(0, 100, 100.5, 99.0, 99.5, v=1000)
    signal = _c(1, 99.5, 101.5, 99.4, 101.2, v=2000)
    prior_vwap = 100.0
    signal_vwap = 100.0
    assert long_signal(
        prior, signal, prior_vwap, signal_vwap, vol_sma=1000.0, atr=1.0
    )
    bad_prior = _c(0, 100, 100.5, 99.0, 100.0, v=1000)
    assert not long_signal(
        bad_prior, signal, prior_vwap, signal_vwap, vol_sma=1000.0, atr=1.0
    )
    high_low = _c(1, 100.2, 101.5, 100.2, 101.2, v=2000)
    assert not long_signal(
        prior, high_low, prior_vwap, signal_vwap, vol_sma=1000.0, atr=1.0
    )
    assert not long_signal(
        prior, signal, prior_vwap, signal_vwap, vol_sma=1000.0, atr=0.01
    )


def test_short_signal_mirror():
    prior = _c(0, 100, 101.0, 99.5, 100.5, v=1000)
    signal = _c(1, 100.5, 100.6, 98.5, 98.8, v=2000)
    assert short_signal(prior, signal, 100.0, 100.0, vol_sma=1000.0, atr=1.0)


def test_time_stop_only_if_not_1r():
    strat = VwapBounceVol()
    entry = 100.0
    stop = 99.0
    pos = Position(
        symbol="BTCUSDT",
        side=Side.LONG,
        leverage=3.0,
        legs=[PositionLeg(entry_price=entry, size=0.1, stop_price=stop)],
    )
    strat._live["BTCUSDT"] = {
        "bars_open": 23,
        "max_hold": 24,
        "stop_distance": 1.0,
        "entry": entry,
        "side": Side.LONG,
        "effective_stop": stop,
        "take_profit": 102.0,
        "reached_1r": False,
        "original_size_usd": 200.0,
    }
    intents = strat._manage_open(
        symbol="BTCUSDT", book=_book(100.5), position=pos, bar_ts=_ts(100)
    )
    assert len(intents) == 1 and intents[0].meta["reason"] == "time_stop"

    strat._live["BTCUSDT"]["bars_open"] = 23
    strat._live["BTCUSDT"]["reached_1r"] = True
    strat._live["BTCUSDT"]["effective_stop"] = 100.16
    intents = strat._manage_open(
        symbol="BTCUSDT", book=_book(100.5), position=pos, bar_ts=_ts(101)
    )
    assert intents == []


def test_no_same_bar_reentry_after_stop():
    strat = VwapBounceVol()
    bar_ts = _ts(50)
    strat._no_reentry_ts["BTCUSDT"] = bar_ts
    candles = []
    px = 100.0
    for i in range(40):
        candles.append(_c(i, px, px + 1, px - 1, px, v=1000))
    candles[-1] = Candle(
        symbol="BTCUSDT",
        ts=bar_ts,
        open=100,
        high=101,
        low=99,
        close=100.5,
        volume=5000,
    )
    intents = strat.on_bar("BTCUSDT", candles, _book(100.5, bar_ts), clock=bar_ts)
    assert intents == []


def test_daily_entry_cap():
    strat = VwapBounceVol(max_entries_per_day=3)
    strat._entries_day = _ts(10).date()
    strat._entries_today = 3
    candles = [_c(i, 100, 101, 99, 100, v=1000) for i in range(40)]
    intents = strat.on_bar("BTCUSDT", candles, _book(100.0), clock=_ts(10))
    assert intents == []
