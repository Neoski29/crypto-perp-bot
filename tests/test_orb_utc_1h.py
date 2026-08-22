"""Tests for orb_utc_1h opening-range breakout."""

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
from crypto_perp_bot.strategy_adapter import build_strategy
from crypto_perp_bot.strategy_adapter.orb_utc_1h import (
    OrbUtc1h,
    is_15m_bar_close,
    opening_range_hl,
    orb_stop,
    stop_cap_distance,
)

UTC = timezone.utc


def _ts(hour: int, minute: int, day: int = 1) -> datetime:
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
        ts=ts or _ts(2, 10),
    )


def test_is_15m_bar_close():
    assert is_15m_bar_close(_ts(1, 10)) is True
    assert is_15m_bar_close(_ts(1, 25)) is True
    assert is_15m_bar_close(_ts(1, 0)) is False
    assert is_15m_bar_close(_ts(1, 5)) is False


def test_opening_range_hl():
    bars = []
    start = _ts(0, 0)
    for i in range(12):
        ts = start + timedelta(minutes=5 * i)
        # highs climb to 110, lows down to 90
        bars.append(_c(ts, 100, 100 + i, 100 - i, 100))
    # after 01:00 filler
    bars.append(_c(_ts(1, 0), 105, 112, 104, 111))
    day = start.date()
    hl = opening_range_hl(bars, day)
    assert hl is not None
    h, l = hl
    assert abs(h - 111.0) < 1e-9  # max high in hour0: 100+11=111
    assert abs(l - 89.0) < 1e-9  # min low: 100-11=89


def test_stop_cap():
    assert abs(stop_cap_distance(10.0, 100.0) - 1.0) < 1e-12  # 1% caps
    assert abs(stop_cap_distance(0.4, 100.0) - 0.6) < 1e-12  # 1.5*0.4=0.6


def test_orb_stop_capped():
    # Wide range: L far below → cap at 1%
    stop, dist = orb_stop(Side.LONG, 100.0, 105.0, 90.0, atr=10.0)
    assert abs(dist - 1.0) < 1e-12
    assert abs(stop - 99.0) < 1e-12
    stop_s, dist_s = orb_stop(Side.SHORT, 100.0, 110.0, 95.0, atr=10.0)
    assert abs(dist_s - 1.0) < 1e-12
    assert abs(stop_s - 101.0) < 1e-12


def test_orb_stop_uses_range_when_tighter():
    # L only 0.3 below entry; cap=min(1.5*1,1%)=1.0 > 0.3 → use L
    stop, dist = orb_stop(Side.LONG, 100.0, 101.0, 99.7, atr=1.0)
    assert abs(stop - 99.7) < 1e-12
    assert abs(dist - 0.3) < 1e-12


def _series_with_range_and_break(
    *, direction: str = "long", n_15m_after: int = 20
) -> list[Candle]:
    """Build 5m series: full 00:00 hour range, then breakout after 01:00."""
    out: list[Candle] = []
    # Prior day padding for ATR
    start = datetime(2026, 5, 31, 12, 0, tzinfo=UTC)
    for i in range(200):
        ts = start + timedelta(minutes=5 * i)
        px = 100.0
        out.append(_c(ts, px, px + 0.5, px - 0.5, px))
    # June 1 00:00–00:55 range H=102 L=98
    for i in range(12):
        ts = _ts(0, 5 * i)
        out.append(_c(ts, 100, 102, 98, 100))
    # After 01:00: grind then break
    # Need enough 15m bars; from 01:00 onward
    base = _ts(1, 0)
    for i in range(n_15m_after * 3):
        ts = base + timedelta(minutes=5 * i)
        if direction == "long":
            px = 103.0 if i >= 3 else 100.5  # break after first 15m
            out.append(_c(ts, px, px + 0.2, px - 0.2, px))
        else:
            px = 97.0 if i >= 3 else 99.5
            out.append(_c(ts, px, px + 0.2, px - 0.2, px))
    return out


def test_long_entry_on_15m_close_above_range():
    strat = OrbUtc1h()
    candles = _series_with_range_and_break(direction="long")
    # Find a 15m close bar after break (minute%15==10, hour>=1, close>102)
    signal_ts = None
    for c in reversed(candles):
        u = c.ts
        if u.day == 1 and u.hour >= 1 and is_15m_bar_close(u) and c.close > 102:
            signal_ts = u
            break
    assert signal_ts is not None
    # Truncate to signal bar
    idx = next(i for i, c in enumerate(candles) if c.ts == signal_ts)
    window = candles[: idx + 1]
    book = _book(float(window[-1].close), ts=signal_ts)
    intents = strat.on_bar("BTCUSDT", window, book, clock=signal_ts)
    assert len(intents) == 1
    assert intents[0].action == IntentAction.OPEN
    assert intents[0].side == Side.LONG


def test_no_entry_before_01():
    strat = OrbUtc1h()
    candles = _series_with_range_and_break(direction="long")
    # 00:55 bar
    ts = _ts(0, 55)
    window = [c for c in candles if c.ts <= ts]
    book = _book(100.0, ts=ts)
    assert strat.on_bar("BTCUSDT", window, book, clock=ts) == []


def test_flat_at_2300():
    strat = OrbUtc1h()
    entry = 100.0
    stop = 99.0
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
        "stop_distance": 1.0,
        "take_profit": 102.0,
        "range_high": 101.0,
        "range_low": 99.0,
        "original_size_usd": 200.0,
    }
    ts = _ts(23, 0)
    intents = strat._manage_open(
        symbol="BTCUSDT", book=_book(100.5, ts=ts), position=pos, bar_ts=ts, now=ts
    )
    assert len(intents) == 1
    assert intents[0].meta["reason"] == "time_flat_2300"


def test_build_strategy_registry():
    s = build_strategy("orb_utc_1h", risk_pct=0.02, leverage=3.0, allow_hybrid_add=False)
    assert s.name == "orb_utc_1h"
    assert s.risk_pct == 0.02
    assert s.allow_hybrid_add is False
