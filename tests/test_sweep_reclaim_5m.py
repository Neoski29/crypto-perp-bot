"""Sweep → maker reclaim 5m — Donchian N-bar sweep, pending limit, no lookahead."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from crypto_perp_bot.execution.mexc_stub import MexcClientStub
from crypto_perp_bot.models import Candle, IntentAction, OrderBookSnapshot, Side
from crypto_perp_bot.strategy_adapter import build_strategy
from crypto_perp_bot.strategy_adapter.sweep_reclaim_5m import (
    LOOKBACKS,
    MAX_ENTRIES_PER_DAY,
    MIN_STOP_PCT,
    SESSION_END_HOUR_UTC,
    SESSION_START_HOUR_UTC,
    SWEEP_MIN_PCT,
    SWING_BARS_5M,
    TIME_STOP_MINUTES,
    SweepReclaim5m,
    detect_sweep_reclaim,
    in_london_ny_session,
    is_5m_bar_close,
    nbar_swing,
    stop_too_tight,
    swing_window_5m,
    sweep_pct_through,
)

UTC = timezone.utc
BASE = datetime(2026, 2, 16, 7, 0, tzinfo=UTC)


def _c(
    i: int,
    o: float,
    h: float,
    l: float,
    cl: float,
    *,
    symbol: str = "BTCUSDT",
    base: datetime = BASE,
) -> Candle:
    return Candle(
        symbol=symbol,
        ts=base + timedelta(minutes=5 * i),
        open=o,
        high=h,
        low=l,
        close=cl,
        volume=10.0,
    )


def _book(mid: float, ts=None, spread_bps: float = 1.0) -> OrderBookSnapshot:
    half = mid * (spread_bps / 10_000.0) / 2.0
    return OrderBookSnapshot(
        symbol="BTCUSDT",
        bid=mid - half,
        ask=mid + half,
        bid_depth_10bps_usd=200_000.0,
        ask_depth_10bps_usd=200_000.0,
        volume_24h_usd=5e9,
        funding_rate=0.0,
        ts=ts or BASE,
    )


def _flat_window(n: int, lo: float = 100.0, hi: float = 110.0, *, base: datetime = BASE) -> list[Candle]:
    """N bars whose Donchian extremes are exactly lo/hi, signal excluded later."""
    bars: list[Candle] = []
    for i in range(n):
        # Keep interiors inside (lo, hi); pin extremes on first/last.
        if i == 0:
            bars.append(_c(i, lo + 0.5, lo + 1.0, lo, lo + 0.4, base=base))
        elif i == n - 1:
            bars.append(_c(i, hi - 1.0, hi, hi - 1.2, hi - 0.5, base=base))
        else:
            px = lo + (hi - lo) * i / max(n - 1, 1)
            bars.append(_c(i, px, min(hi - 0.05, px + 0.2), max(lo + 0.05, px - 0.2), px, base=base))
    return bars


def _long_setup(n: int = SWING_BARS_5M, *, base: datetime = BASE) -> tuple[list[Candle], float, float]:
    hist = _flat_window(n, 100.0, 110.0, base=base)
    sw = nbar_swing(hist)
    assert sw is not None
    swing_high, swing_low = sw
    # Sweep ≥0.4% so min-stop passes (0.15% would be skipped).
    extreme = swing_low * (1.0 - 0.005)
    sig = _c(
        n,
        swing_low + 0.2,
        swing_low + 0.6,
        extreme,
        swing_low + 0.35,
        base=base,
    )
    hist.append(sig)
    return hist, swing_low, extreme


def test_registry_and_defaults():
    s = build_strategy("sweep_reclaim_5m", leverage=3.0, risk_pct=0.02)
    assert isinstance(s, SweepReclaim5m)
    assert s.display_name == "Sweep-5m"
    assert s.swing_bars == 24
    assert s.max_entries_per_day == 6
    assert s.time_stop_minutes == 60
    assert s.time_stop_bars == 12
    assert s.session_filter is True
    assert s.allow_hybrid_add is False
    assert LOOKBACKS == (12, 24)
    assert 18 not in LOOKBACKS
    assert SWING_BARS_5M == 24
    assert SWEEP_MIN_PCT == 0.0015
    assert MIN_STOP_PCT == 0.004
    assert TIME_STOP_MINUTES == 60
    assert MAX_ENTRIES_PER_DAY == 6
    assert SESSION_START_HOUR_UTC == 7
    assert SESSION_END_HOUR_UTC == 20


def test_5m_clock_and_session():
    assert is_5m_bar_close(BASE)
    assert is_5m_bar_close(BASE + timedelta(minutes=5))
    assert not is_5m_bar_close(BASE + timedelta(minutes=1))
    assert in_london_ny_session(datetime(2026, 2, 16, 7, 0, tzinfo=UTC))
    assert in_london_ny_session(datetime(2026, 2, 16, 19, 55, tzinfo=UTC))
    assert not in_london_ny_session(datetime(2026, 2, 16, 6, 55, tzinfo=UTC))
    assert not in_london_ny_session(datetime(2026, 2, 16, 20, 0, tzinfo=UTC))


def test_swing_excludes_signal_and_is_donchian():
    bars = _flat_window(24, 100.0, 110.0) + [_c(24, 99.0, 111.0, 98.0, 100.5)]
    window = swing_window_5m(bars, 24)
    assert len(window) == 24
    assert window[-1].ts != bars[-1].ts
    sw = nbar_swing(window)
    assert sw is not None
    assert sw[0] == pytest.approx(110.0)
    assert sw[1] == pytest.approx(100.0)
    # Signal extremes must not leak into the swing.
    assert sw[0] < 111.0
    assert sw[1] > 98.0


def test_detect_long_sweep_reclaim():
    sig = _c(0, 100.2, 100.8, 99.5, 100.3)
    out = detect_sweep_reclaim(sig, 110.0, 100.0)
    assert out is not None
    side, level, extreme = out
    assert side == Side.LONG
    assert level == pytest.approx(100.0)
    assert extreme == pytest.approx(99.5)
    assert sweep_pct_through(100.0, 99.5, side=Side.LONG) == pytest.approx(0.005)


def test_detect_short_sweep_reclaim():
    sig = _c(0, 109.8, 110.55, 109.4, 109.7)
    out = detect_sweep_reclaim(sig, 110.0, 100.0)
    assert out is not None
    side, level, extreme = out
    assert side == Side.SHORT
    assert level == pytest.approx(110.0)
    assert extreme == pytest.approx(110.55)


def test_no_reclaim_is_not_a_signal():
    # Swept the low but closed back below the level — no reclaim.
    sig = _c(0, 100.1, 100.2, 99.5, 99.8)
    assert detect_sweep_reclaim(sig, 110.0, 100.0) is None


def test_shallow_sweep_below_015_is_ignored():
    # 0.10% through the low — not a sweep.
    sig = _c(0, 100.2, 100.5, 99.90, 100.3)
    assert sweep_pct_through(100.0, 99.90, side=Side.LONG) == pytest.approx(0.001)
    assert detect_sweep_reclaim(sig, 110.0, 100.0) is None


def test_dual_sweep_skipped():
    sig = _c(0, 105.0, 110.6, 99.4, 105.0)
    assert detect_sweep_reclaim(sig, 110.0, 100.0) is None


def test_min_stop_skips_015_to_039_sweeps():
    # 0.20% sweep reclaims but stop < 0.4% → skip.
    hist = _flat_window(24, 100.0, 110.0)
    extreme = 100.0 * (1.0 - 0.002)
    hist.append(_c(24, 100.1, 100.4, extreme, 100.25))
    assert detect_sweep_reclaim(hist[-1], 110.0, 100.0) is not None
    assert stop_too_tight(100.0, extreme, 0.004) is True
    strat = SweepReclaim5m(swing_bars=24)
    intents = strat.on_bar("BTCUSDT", hist, _book(100.3, ts=hist[-1].ts), clock=hist[-1].ts)
    assert intents == []
    assert "BTCUSDT" not in strat._pending


def test_signal_then_later_maker_fill_no_lookahead():
    hist, entry, stop = _long_setup(24)
    strat = SweepReclaim5m(swing_bars=24)
    book = _book(entry + 0.4, ts=hist[-1].ts)
    intents = strat.on_bar("BTCUSDT", hist, book, clock=hist[-1].ts)
    assert intents == []
    assert "BTCUSDT" in strat._pending
    assert strat._entries_today == 1
    # Same bar again — still no fill.
    assert strat.on_bar("BTCUSDT", hist, book, clock=hist[-1].ts) == []

    nxt = _c(25, entry + 0.2, entry + 0.25, entry - 0.01, entry + 0.05)
    intents = strat.on_bar(
        "BTCUSDT", hist + [nxt], _book(nxt.close, ts=nxt.ts), clock=nxt.ts
    )
    assert len(intents) == 1
    intent = intents[0]
    assert intent.action == IntentAction.OPEN
    assert intent.side == Side.LONG
    assert intent.is_maker is True
    assert intent.limit_price == pytest.approx(entry, rel=1e-9)
    assert intent.stop_price == pytest.approx(stop, rel=1e-6)
    assert intent.meta.get("tf") == "5m"
    assert intent.meta.get("setup") == "sweep_reclaim_5m"
    assert "fib618" not in intent.meta
    assert "BTCUSDT" not in strat._pending


def test_gap_through_is_taker():
    hist, entry, stop = _long_setup(24)
    strat = SweepReclaim5m(swing_bars=24)
    strat.on_bar("BTCUSDT", hist, _book(entry + 0.4, ts=hist[-1].ts), clock=hist[-1].ts)
    # Open already through the limit after a close above it.
    nxt = _c(25, entry - 0.2, entry - 0.05, entry - 0.25, entry - 0.1)
    # stop is 99.5; this bar low 99.75 does not invalidate
    intents = strat.on_bar(
        "BTCUSDT", hist + [nxt], _book(nxt.close, ts=nxt.ts), clock=nxt.ts
    )
    assert len(intents) == 1
    assert intents[0].is_maker is False
    assert intents[0].meta.get("fill_kind") == "taker_gap"
    assert intents[0].stop_price == pytest.approx(stop, rel=1e-6)


def test_eth_ignored_and_max_six_per_utc_day():
    hist, entry, _ = _long_setup(24)
    strat = SweepReclaim5m(swing_bars=24, max_entries_per_day=6)
    book = _book(entry + 0.4, ts=hist[-1].ts)
    assert strat.on_bar("ETHUSDT", hist, book, clock=hist[-1].ts) == []
    for k in range(6):
        i = 24 + k
        bars = hist[:-1] + [_c(i, entry + 0.2, entry + 0.6, entry * 0.995, entry + 0.35)]
        strat._pending.clear()
        strat.on_bar("BTCUSDT", bars, _book(entry + 0.4, ts=bars[-1].ts), clock=bars[-1].ts)
    assert strat._entries_today == 6
    extra = hist[:-1] + [_c(40, entry + 0.2, entry + 0.6, entry * 0.995, entry + 0.35)]
    strat._pending.clear()
    strat.on_bar("BTCUSDT", extra, _book(entry + 0.4, ts=extra[-1].ts), clock=extra[-1].ts)
    assert strat._entries_today == 6


def test_session_filter_blocks_asia():
    asia = datetime(2026, 2, 16, 0, 0, tzinfo=UTC)
    hist, entry, _ = _long_setup(24, base=asia)
    strat = SweepReclaim5m(swing_bars=24, session_filter=True)
    assert strat.on_bar("BTCUSDT", hist, _book(entry + 0.4, ts=hist[-1].ts), clock=hist[-1].ts) == []
    assert "BTCUSDT" not in strat._pending


def test_pending_cancelled_after_ny_close():
    hist, entry, _ = _long_setup(24)
    strat = SweepReclaim5m(swing_bars=24, session_filter=True)
    strat.on_bar("BTCUSDT", hist, _book(entry + 0.4, ts=hist[-1].ts), clock=hist[-1].ts)
    assert "BTCUSDT" in strat._pending
    after = Candle(
        symbol="BTCUSDT",
        ts=datetime(2026, 2, 16, 20, 0, tzinfo=UTC),
        open=entry + 0.2,
        high=entry + 0.3,
        low=entry - 0.01,
        close=entry + 0.1,
        volume=10.0,
    )
    intents = strat.on_bar(
        "BTCUSDT", hist + [after], _book(after.close, ts=after.ts), clock=after.ts
    )
    assert intents == []
    assert "BTCUSDT" not in strat._pending


def test_lookback_12_excludes_signal():
    bars = _flat_window(13, 100.0, 110.0)
    window = swing_window_5m(bars, 12)
    assert len(window) == 12
    assert window[-1].ts != bars[-1].ts


def test_live_place_order_still_locked():
    with pytest.raises(RuntimeError, match="LIVE ORDER PLACEMENT DISABLED"):
        MexcClientStub(execution_mode="paper").place_order(symbol="BTCUSDT")
    with pytest.raises(RuntimeError, match="LIVE ORDER PLACEMENT DISABLED"):
        MexcClientStub(execution_mode="live").place_order(symbol="BTCUSDT")
