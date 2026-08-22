"""Tests for donchian_90_fund_filter entry/exit/funding filter."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from crypto_perp_bot.models import (
    IntentAction,
    OrderBookSnapshot,
    Position,
    PositionLeg,
    Side,
    Candle,
)
from crypto_perp_bot.strategy_adapter.donchian_90_fund_filter import (
    Donchian90FundFilter,
    resample_4h_group48,
)
from crypto_perp_bot.strategy_adapter.donchian_4h_breakout import is_4h_bar_close
from crypto_perp_bot.strategy_adapter.trend_funding_gate_4h import (
    funding_blocks_long,
    funding_blocks_short,
)
from crypto_perp_bot.strategy_adapter import build_strategy

UTC = timezone.utc


def _ts_at(hour: int, minute: int, day: int = 1) -> datetime:
    return datetime(2026, 6, day, hour, minute, tzinfo=UTC)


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


def _build_5m_series(
    n_4h: int,
    *,
    base: float = 100.0,
    breakout_last: bool = False,
    direction: str = "long",
) -> list[Candle]:
    out: list[Candle] = []
    start = datetime(2026, 6, 1, 0, 0, tzinfo=UTC)
    total_5m = n_4h * 48
    for i in range(total_5m):
        ts = start + timedelta(minutes=5 * i)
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


def test_funding_filter_helpers():
    assert funding_blocks_long(0.0004) is True
    assert funding_blocks_long(0.0003) is False
    assert funding_blocks_short(-0.0004) is True
    assert funding_blocks_short(-0.0003) is False


def test_resample_group48():
    candles = _build_5m_series(5)
    bars = resample_4h_group48(candles)
    assert len(bars) == 5
    assert is_4h_bar_close(bars[-1].ts)


def test_long_breakout_blocked_by_funding():
    candles = _build_5m_series(40, breakout_last=True, direction="long")
    strat = Donchian90FundFilter()
    book = _book(candles[-1].close, ts=candles[-1].ts, funding=0.0005)
    intents = strat.on_bar("BTCUSDT", candles, book, clock=candles[-1].ts)
    assert intents == []


def test_long_breakout_when_funding_ok():
    candles = _build_5m_series(40, breakout_last=True, direction="long")
    strat = Donchian90FundFilter()
    book = _book(candles[-1].close, ts=candles[-1].ts, funding=0.0001)
    intents = strat.on_bar("BTCUSDT", candles, book, clock=candles[-1].ts)
    assert len(intents) == 1
    assert intents[0].action == IntentAction.OPEN
    assert intents[0].side == Side.LONG
    assert intents[0].stop_price < intents[0].entry_price


def test_short_breakout_blocked_by_funding():
    candles = _build_5m_series(40, breakout_last=True, direction="short")
    strat = Donchian90FundFilter()
    book = _book(candles[-1].close, ts=candles[-1].ts, funding=-0.0005)
    intents = strat.on_bar("BTCUSDT", candles, book, clock=candles[-1].ts)
    assert intents == []


def test_channel_exit_long():
    strat = Donchian90FundFilter()
    entry = 120.0
    stop = 80.0  # hard stop far below so channel exit wins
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
        "stop_distance": 40.0,
        "atr_4h": 1.0,
        "original_size_usd": 200.0,
    }
    # Build series ending with a close below prior 10 LL but above hard stop
    candles = _build_5m_series(40, base=100.0)
    last_bucket_start = 39 * 48
    for j in range(48):
        i = last_bucket_start + j
        ts = candles[i].ts
        px = 90.0
        candles[i] = _c(ts, px, px + 0.2, px - 0.2, px)
    book = _book(90.0, ts=candles[-1].ts)
    intents = strat.on_bar("BTCUSDT", candles, book, position=pos, clock=candles[-1].ts)
    assert len(intents) == 1
    assert intents[0].meta.get("reason") == "channel_exit"


def test_hard_stop_disaster():
    strat = Donchian90FundFilter()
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
    candles = _build_5m_series(40)
    ts = candles[100].ts.replace(minute=10)
    book = _book(98.0, ts=ts)
    intents = strat.on_bar("BTCUSDT", candles, book, position=pos, clock=ts)
    assert len(intents) == 1
    assert intents[0].meta.get("reason") == "stop_hit"


def test_build_strategy_registry():
    s = build_strategy("donchian_90_fund_filter", leverage=3.0, risk_pct=0.02)
    assert s.name == "donchian_90_fund_filter"
    assert s.risk_pct == 0.02
    assert s.allow_hybrid_add is False
