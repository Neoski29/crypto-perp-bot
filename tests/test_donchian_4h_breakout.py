"""Tests for donchian_4h_breakout entry/exit/hard-stop rules."""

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
from crypto_perp_bot.strategy_adapter.donchian_4h_breakout import (
    Donchian4hBreakout,
    hard_stop_price,
    is_4h_bar_close,
    long_channel_exit,
    long_entry,
    resample_4h_utc,
    short_channel_exit,
    short_entry,
    stop_distance_px,
)
from crypto_perp_bot.strategy_adapter import build_strategy

UTC = timezone.utc


def _ts_at(hour: int, minute: int, day: int = 1) -> datetime:
    return datetime(2026, 6, day, hour, minute, tzinfo=UTC)


def _c(ts: datetime, o, h, l, c, v=1000.0, symbol="BTCUSDT") -> Candle:
    return Candle(symbol=symbol, ts=ts, open=o, high=h, low=l, close=c, volume=v)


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
        ts=ts or _ts_at(3, 55),
    )


def test_is_4h_bar_close():
    assert is_4h_bar_close(_ts_at(3, 55))
    assert is_4h_bar_close(_ts_at(7, 55))
    assert is_4h_bar_close(_ts_at(23, 55))
    assert not is_4h_bar_close(_ts_at(3, 50))
    assert not is_4h_bar_close(_ts_at(4, 0))
    assert not is_4h_bar_close(_ts_at(2, 55))


def test_stop_distance_caps_at_1_5pct():
    # 2×ATR=10, 1.5% of 100=1.5 → 1.5
    assert abs(stop_distance_px(5.0, 100.0) - 1.5) < 1e-12
    # 2×ATR=0.5 < 1.5 → 0.5
    assert abs(stop_distance_px(0.25, 100.0) - 0.5) < 1e-12


def test_hard_stop_beyond_entry():
    stop, dist = hard_stop_price(Side.LONG, 100.0, 0.5)  # dist=min(1.0,1.5)=1.0
    assert abs(dist - 1.0) < 1e-12
    assert abs(stop - 99.0) < 1e-12
    stop_s, _ = hard_stop_price(Side.SHORT, 100.0, 0.5)
    assert abs(stop_s - 101.0) < 1e-12


def test_entry_exit_helpers():
    assert long_entry(101.0, 100.0)
    assert not long_entry(100.0, 100.0)
    assert short_entry(99.0, 100.0)
    assert long_channel_exit(99.0, 100.0)
    assert short_channel_exit(101.0, 100.0)


def _build_5m_series(
    n_4h: int,
    *,
    base: float = 100.0,
    breakout_last: bool = False,
    direction: str = "long",
) -> list[Candle]:
    """Build n_4h complete UTC 4h buckets of 5m bars starting at 00:00."""
    out: list[Candle] = []
    start = datetime(2026, 6, 1, 0, 0, tzinfo=UTC)
    total_5m = n_4h * 48
    for i in range(total_5m):
        ts = start + timedelta(minutes=5 * i)
        # Gentle uptrend; last 4h spikes for breakout
        bucket = i // 48
        px = base + bucket * 0.1
        hi, lo = px + 0.5, px - 0.5
        if breakout_last and bucket == n_4h - 1:
            if direction == "long":
                px = base + (n_4h - 1) * 0.1 + 20.0
                hi, lo = px + 0.5, px - 0.5
            else:
                px = base - 20.0
                hi, lo = px + 0.5, px - 0.5
        out.append(_c(ts, px, hi, lo, px, v=1000.0))
    return out


def test_resample_4h_utc_complete_buckets():
    candles = _build_5m_series(5)
    bars = resample_4h_utc(candles)
    assert len(bars) == 5
    assert is_4h_bar_close(bars[-1].ts)


def test_long_breakout_emits_open_on_4h_close():
    # Need ≥ ENTRY+ATR+2 = 36 bars; use 40
    candles = _build_5m_series(40, breakout_last=True, direction="long")
    strat = Donchian4hBreakout()
    book = _book(candles[-1].close, ts=candles[-1].ts)
    intents = strat.on_bar("BTCUSDT", candles, book, clock=candles[-1].ts)
    assert len(intents) == 1
    assert intents[0].action == IntentAction.OPEN
    assert intents[0].side == Side.LONG
    assert intents[0].stop_price < intents[0].entry_price


def test_no_entry_mid_bucket():
    candles = _build_5m_series(40, breakout_last=True, direction="long")
    # Drop last bar so we are not at :55 of a 4h close... actually series ends at close.
    # Remove last bar and add a mid-bucket stamp instead.
    mid = candles[:-1]  # ends at previous 5m (3:50 of last bucket) — incomplete last bucket
    # Use complete prior buckets but clock on a non-close bar inside an incomplete bucket
    strat = Donchian4hBreakout()
    ts = candles[-2].ts  # 3:50
    assert not is_4h_bar_close(ts)
    book = _book(candles[-2].close, ts=ts)
    intents = strat.on_bar("BTCUSDT", mid, book, clock=ts)
    assert intents == []


def test_channel_exit_long():
    strat = Donchian4hBreakout()
    entry = 120.0
    stop = 118.0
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
        "atr_4h": 1.0,
        "original_size_usd": 200.0,
    }
    # Build 4h history where prior 10 lows are high, current close dumps below
    candles = _build_5m_series(40, base=120.0)
    # Force last 4h close well below prior lows
    for i in range(48):
        idx = -(48 - i)
        c = candles[idx]
        candles[idx] = _c(c.ts, 90.0, 91.0, 89.0, 90.0)
    book = _book(90.0, ts=candles[-1].ts)
    intents = strat.on_bar(
        "BTCUSDT", candles, book, position=pos, clock=candles[-1].ts
    )
    assert len(intents) == 1
    assert intents[0].action == IntentAction.CLOSE
    assert intents[0].meta.get("reason") in ("channel_exit", "stop_hit")


def test_hard_stop_disaster_mid_bucket():
    strat = Donchian4hBreakout()
    entry = 100.0
    stop = 98.5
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
        "stop_distance": 1.5,
        "atr_4h": 1.0,
        "original_size_usd": 200.0,
    }
    candles = _build_5m_series(40, base=100.0)
    # Mid-bucket timestamp (not 4h close)
    ts = _ts_at(1, 10, day=10)
    # Ensure history still resamples enough complete buckets
    book = _book(98.0, ts=ts)  # below hard stop
    intents = strat.on_bar("BTCUSDT", candles, book, position=pos, clock=ts)
    assert len(intents) == 1
    assert intents[0].meta.get("reason") == "stop_hit"


def test_build_strategy_registry():
    s = build_strategy("donchian_4h_breakout", leverage=3.0, risk_pct=0.02)
    assert s.name == "donchian_4h_breakout"
    assert s.risk_pct == 0.02
    assert s.allow_hybrid_add is False
