"""Tests for trend_funding_gate_4h entry/exit/funding gate."""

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
from crypto_perp_bot.strategy_adapter.trend_funding_gate_4h import (
    TrendFundingGate4h,
    ema_last,
    funding_blocks_long,
    funding_blocks_short,
    long_ema_trend,
    short_ema_trend,
)
from crypto_perp_bot.strategy_adapter.donchian_4h_breakout import is_4h_bar_close
from crypto_perp_bot.strategy_adapter import build_strategy

UTC = timezone.utc


def _ts_at(hour: int, minute: int, day: int = 1) -> datetime:
    return datetime(2026, 1, day, hour, minute, tzinfo=UTC)


def _c(ts: datetime, o, h, l, c, v=1000.0, symbol="BTCUSDT") -> Candle:
    return Candle(symbol=symbol, ts=ts, open=o, high=h, low=l, close=c, volume=v)


def _book(mid: float, ts=None, funding: float = 0.0) -> OrderBookSnapshot:
    half = mid * 0.00005
    return OrderBookSnapshot(
        symbol="BTCUSDT",
        bid=mid - half,
        ask=mid + half,
        bid_depth_10bps_usd=200_000.0,
        ask_depth_10bps_usd=200_000.0,
        volume_24h_usd=5e9,
        funding_rate=funding,
        ts=ts or _ts_at(3, 55),
    )


def test_funding_gate_helpers():
    assert funding_blocks_long(0.0004) is True
    assert funding_blocks_long(0.0003) is False
    assert funding_blocks_long(0.0) is False
    assert funding_blocks_short(-0.0004) is True
    assert funding_blocks_short(-0.0003) is False
    assert funding_blocks_short(0.0) is False


def test_ema_helpers():
    closes = [float(i) for i in range(1, 220)]
    e50 = ema_last(closes, 50)
    e200 = ema_last(closes, 200)
    assert e50 > e200
    assert long_ema_trend(e50, e200)
    assert not short_ema_trend(e50, e200)


def _build_5m_uptrend(n_4h: int, *, base: float = 100.0) -> list[Candle]:
    """Rising series so EMA50 > EMA200 after enough bars."""
    out: list[Candle] = []
    start = datetime(2025, 10, 1, 0, 0, tzinfo=UTC)
    total_5m = n_4h * 48
    for i in range(total_5m):
        ts = start + timedelta(minutes=5 * i)
        bucket = i // 48
        px = base + bucket * 0.5
        out.append(_c(ts, px, px + 0.4, px - 0.4, px, v=1000.0))
    return out


def test_ema_long_entry_blocked_by_funding():
    candles = _build_5m_uptrend(220)
    strat = TrendFundingGate4h()
    book = _book(candles[-1].close, ts=candles[-1].ts, funding=0.0005)
    assert is_4h_bar_close(candles[-1].ts)
    intents = strat.on_bar("BTCUSDT", candles, book, clock=candles[-1].ts)
    assert intents == []


def test_ema_long_entry_when_funding_ok():
    candles = _build_5m_uptrend(220)
    strat = TrendFundingGate4h()
    book = _book(candles[-1].close, ts=candles[-1].ts, funding=0.0001)
    intents = strat.on_bar("BTCUSDT", candles, book, clock=candles[-1].ts)
    assert len(intents) == 1
    assert intents[0].action == IntentAction.OPEN
    assert intents[0].side == Side.LONG
    assert intents[0].stop_price < intents[0].entry_price


def test_hard_stop_disaster():
    strat = TrendFundingGate4h()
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
    candles = _build_5m_uptrend(220)
    ts = candles[100].ts
    # force mid-bucket
    ts = ts.replace(minute=10)
    book = _book(98.0, ts=ts)
    intents = strat.on_bar("BTCUSDT", candles, book, position=pos, clock=ts)
    assert len(intents) == 1
    assert intents[0].meta.get("reason") == "stop_hit"


def test_build_strategy_registry():
    s = build_strategy("trend_funding_gate_4h", leverage=3.0, risk_pct=0.02)
    assert s.name == "trend_funding_gate_4h"
    assert s.risk_pct == 0.02
    assert s.allow_hybrid_add is False
