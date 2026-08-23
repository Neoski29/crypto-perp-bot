"""Level-stack magnets 5m — prior-day/week/Asia reclaim, pending limit, no lookahead."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from crypto_perp_bot.execution.mexc_stub import MexcClientStub
from crypto_perp_bot.models import Candle, IntentAction, OrderBookSnapshot, Side
from crypto_perp_bot.strategy_adapter import build_strategy
from crypto_perp_bot.strategy_adapter.level_stack_5m import (
    ASIA_END_HOUR_UTC,
    LEVEL_LOOKBACK_5M,
    MAX_ENTRIES_PER_DAY,
    MIN_STOP_PCT,
    SESSION_END_HOUR_UTC,
    SESSION_START_HOUR_UTC,
    TIME_STOP_MINUTES,
    LevelStack5m,
    MagnetLevel,
    asia_reference_day,
    detect_reclaim,
    in_asia_session,
    in_london_ny_session,
    is_5m_bar_close,
    stack_levels,
    stop_beyond_level,
    stop_too_tight,
)

UTC = timezone.utc
# Monday 2026-02-16 07:00 UTC — London open, Asia complete.
LONDON = datetime(2026, 2, 16, 7, 0, tzinfo=UTC)


def _c(
    ts: datetime,
    o: float,
    h: float,
    l: float,
    cl: float,
    *,
    symbol: str = "BTCUSDT",
) -> Candle:
    return Candle(
        symbol=symbol,
        ts=ts,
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
        ts=ts or LONDON,
    )


def _atr_pad(n: int, mid: float = 100.0, *, end: datetime) -> list[Candle]:
    """Quiet 5m bars ending at `end` (inclusive of end) for ATR warmup."""
    bars: list[Candle] = []
    for i in range(n):
        ts = end - timedelta(minutes=5 * (n - 1 - i))
        bars.append(_c(ts, mid, mid + 0.05, mid - 0.05, mid))
    return bars


def _history_with_levels(
    *,
    pdh: float = 110.0,
    pdl: float = 90.0,
    pwh: float = 120.0,
    pwl: float = 80.0,
    asia_h: float = 105.0,
    asia_l: float = 95.0,
    signal: Candle | None = None,
) -> list[Candle]:
    """Sparse prior-week / prior-day / Asia + ATR pad + optional signal."""
    bars: list[Candle] = []
    # Prior ISO week 2026-02-09 (Mon) … 2026-02-15 (Sun)
    bars.append(_c(datetime(2026, 2, 9, 12, 0, tzinfo=UTC), 100.0, pwh, 100.0, 101.0))
    bars.append(_c(datetime(2026, 2, 10, 12, 0, tzinfo=UTC), 100.0, 101.0, pwl, 99.0))
    # Prior UTC day 2026-02-15 (also part of prior week — keep inside week extremes)
    bars.append(_c(datetime(2026, 2, 15, 8, 0, tzinfo=UTC), 100.0, pdh, 100.0, 101.0))
    bars.append(_c(datetime(2026, 2, 15, 16, 0, tzinfo=UTC), 100.0, 101.0, pdl, 99.0))
    # Today Asia 00:00–07:00 UTC
    bars.append(_c(datetime(2026, 2, 16, 1, 0, tzinfo=UTC), 100.0, asia_h, 100.0, 101.0))
    bars.append(_c(datetime(2026, 2, 16, 3, 0, tzinfo=UTC), 100.0, 101.0, asia_l, 99.0))
    # ATR pad just before London (still today, not Asia extremes)
    pad_end = datetime(2026, 2, 16, 6, 55, tzinfo=UTC)
    bars.extend(_atr_pad(16, 100.0, end=pad_end))
    if signal is not None:
        bars.append(signal)
    bars.sort(key=lambda c: c.ts)
    return bars


def _long_pdl_signal(*, extreme: float = 89.4, close: float = 90.4) -> Candle:
    # Pierce prior-day low 90, close back through.
    return _c(LONDON, 90.2, 90.6, extreme, close)


def test_registry_and_defaults():
    s = build_strategy("level_stack_5m", leverage=3.0, risk_pct=0.02)
    assert isinstance(s, LevelStack5m)
    assert s.display_name == "H9-5m"
    assert s.max_entries_per_day == 6
    assert s.time_stop_minutes == 90
    assert s.time_stop_bars == 18
    assert s.session_filter is True
    assert s.allow_hybrid_add is False
    assert MIN_STOP_PCT == 0.005
    assert TIME_STOP_MINUTES == 90
    assert MAX_ENTRIES_PER_DAY == 6
    assert SESSION_START_HOUR_UTC == 7
    assert SESSION_END_HOUR_UTC == 20
    assert ASIA_END_HOUR_UTC == 7
    assert LEVEL_LOOKBACK_5M >= 14 * 288


def test_5m_clock_session_and_asia_day():
    assert is_5m_bar_close(LONDON)
    assert is_5m_bar_close(LONDON + timedelta(minutes=5))
    assert not is_5m_bar_close(LONDON + timedelta(minutes=1))
    assert in_london_ny_session(datetime(2026, 2, 16, 7, 0, tzinfo=UTC))
    assert in_london_ny_session(datetime(2026, 2, 16, 19, 55, tzinfo=UTC))
    assert not in_london_ny_session(datetime(2026, 2, 16, 6, 55, tzinfo=UTC))
    assert not in_london_ny_session(datetime(2026, 2, 16, 20, 0, tzinfo=UTC))
    assert in_asia_session(datetime(2026, 2, 16, 0, 0, tzinfo=UTC))
    assert in_asia_session(datetime(2026, 2, 16, 6, 55, tzinfo=UTC))
    assert not in_asia_session(datetime(2026, 2, 16, 7, 0, tzinfo=UTC))
    assert asia_reference_day(LONDON) == datetime(2026, 2, 16).date()
    assert asia_reference_day(datetime(2026, 2, 16, 6, 55, tzinfo=UTC)) == datetime(
        2026, 2, 15
    ).date()


def test_stack_excludes_signal_and_uses_closed_sessions():
    sig = _c(LONDON, 100.0, 200.0, 10.0, 100.0)
    hist = _history_with_levels(signal=sig)
    levels = stack_levels(hist, LONDON)
    by_tag: dict[str, MagnetLevel] = {}
    for lv in levels:
        for t in lv.tags:
            by_tag[t] = lv
    assert by_tag["pdh"].price == pytest.approx(110.0)
    assert by_tag["pdl"].price == pytest.approx(90.0)
    assert by_tag["pwh"].price == pytest.approx(120.0)
    assert by_tag["pwl"].price == pytest.approx(80.0)
    assert by_tag["asia_h"].price == pytest.approx(105.0)
    assert by_tag["asia_l"].price == pytest.approx(95.0)
    # Signal extremes must not leak.
    assert all(lv.price not in (200.0, 10.0) for lv in levels)


def test_asia_incomplete_uses_prior_day_asia():
    # 03:00 UTC — today's Asia still open; reference = Feb 15 Asia.
    now = datetime(2026, 2, 16, 3, 0, tzinfo=UTC)
    hist = [
        _c(datetime(2026, 2, 15, 1, 0, tzinfo=UTC), 100.0, 107.0, 100.0, 101.0),
        _c(datetime(2026, 2, 15, 2, 0, tzinfo=UTC), 100.0, 101.0, 93.0, 99.0),
        _c(datetime(2026, 2, 16, 1, 0, tzinfo=UTC), 100.0, 111.0, 100.0, 101.0),
        _c(now, 100.0, 101.0, 88.0, 99.0),
    ]
    levels = stack_levels(hist, now)
    asia = [lv for lv in levels if "asia_h" in lv.tags or "asia_l" in lv.tags]
    prices = {t: lv.price for lv in asia for t in lv.tags}
    assert prices["asia_h"] == pytest.approx(107.0)
    assert prices["asia_l"] == pytest.approx(93.0)
    assert 111.0 not in prices.values()
    assert 88.0 not in prices.values()


def test_detect_long_reclaim_pdl():
    sig = _c(LONDON, 90.2, 90.8, 89.5, 90.4)
    levels = [
        MagnetLevel(90.0, "low", ("pdl",)),
        MagnetLevel(110.0, "high", ("pdh",)),
    ]
    out = detect_reclaim(sig, levels)
    assert out is not None
    side, lv = out
    assert side == Side.LONG
    assert lv.price == pytest.approx(90.0)


def test_detect_short_reclaim_pdh():
    sig = _c(LONDON, 109.8, 110.6, 109.4, 109.7)
    levels = [
        MagnetLevel(90.0, "low", ("pdl",)),
        MagnetLevel(110.0, "high", ("pdh",)),
    ]
    out = detect_reclaim(sig, levels)
    assert out is not None
    side, lv = out
    assert side == Side.SHORT
    assert lv.price == pytest.approx(110.0)


def test_no_pierce_or_no_reclaim_is_not_a_signal():
    levels = [MagnetLevel(90.0, "low", ("pdl",))]
    # Touches 90 but does not pierce.
    assert detect_reclaim(_c(LONDON, 90.2, 90.4, 90.0, 90.3), levels) is None
    # Pierces but closes back below — no reclaim.
    assert detect_reclaim(_c(LONDON, 90.1, 90.2, 89.5, 89.8), levels) is None


def test_dual_reclaim_skipped():
    sig = _c(LONDON, 100.0, 110.5, 89.5, 100.0)
    levels = [
        MagnetLevel(90.0, "low", ("pdl",)),
        MagnetLevel(110.0, "high", ("pdh",)),
    ]
    assert detect_reclaim(sig, levels) is None


def test_stacked_same_price_wins_rank():
    sig = _c(LONDON, 90.2, 90.6, 89.4, 90.4)
    levels = [
        MagnetLevel(90.0, "low", ("pdl",)),
        MagnetLevel(90.0, "low", ("pdl", "pwl")),
    ]
    out = detect_reclaim(sig, levels)
    assert out is not None
    assert out[1].stack_n == 2


def test_stop_is_max_of_half_pct_and_atr():
    # ATR small → 0.5%
    stop, dist = stop_beyond_level(Side.LONG, 100.0, atr=0.10)
    assert dist == pytest.approx(0.50)
    assert stop == pytest.approx(99.50)
    # ATR larger than 0.5%
    stop, dist = stop_beyond_level(Side.SHORT, 100.0, atr=0.80)
    assert dist == pytest.approx(0.80)
    assert stop == pytest.approx(100.80)
    assert stop_too_tight(100.0, 99.60, 0.005) is True
    assert stop_too_tight(100.0, 99.50, 0.005) is False


def test_signal_then_later_maker_fill_no_lookahead():
    sig = _long_pdl_signal()
    hist = _history_with_levels(signal=sig)
    strat = LevelStack5m()
    book = _book(90.4, ts=sig.ts)
    intents = strat.on_bar("BTCUSDT", hist, book, clock=sig.ts)
    assert intents == []
    assert "BTCUSDT" in strat._pending
    assert strat._entries_today == 1
    pending = strat._pending["BTCUSDT"]
    assert pending["level"] == pytest.approx(90.0)
    assert pending["stop"] <= 90.0 * (1.0 - MIN_STOP_PCT) + 1e-9
    assert "pdl" in pending["tags"]
    # Same bar again — still no fill.
    assert strat.on_bar("BTCUSDT", hist, book, clock=sig.ts) == []

    nxt = _c(LONDON + timedelta(minutes=5), 90.2, 90.25, 89.99, 90.05)
    intents = strat.on_bar(
        "BTCUSDT", hist + [nxt], _book(nxt.close, ts=nxt.ts), clock=nxt.ts
    )
    assert len(intents) == 1
    intent = intents[0]
    assert intent.action == IntentAction.OPEN
    assert intent.side == Side.LONG
    assert intent.is_maker is True
    assert intent.limit_price == pytest.approx(90.0, rel=1e-9)
    assert intent.meta.get("tf") == "5m"
    assert intent.meta.get("setup") == "level_stack_5m"
    assert "fib618" not in intent.meta
    assert "vwap" not in intent.meta
    assert "BTCUSDT" not in strat._pending


def test_gap_through_is_taker():
    sig = _long_pdl_signal()
    hist = _history_with_levels(signal=sig)
    strat = LevelStack5m()
    strat.on_bar("BTCUSDT", hist, _book(90.4, ts=sig.ts), clock=sig.ts)
    # Open already through the limit after a close above it.
    nxt = _c(LONDON + timedelta(minutes=5), 89.8, 89.95, 89.7, 89.85)
    intents = strat.on_bar(
        "BTCUSDT", hist + [nxt], _book(nxt.close, ts=nxt.ts), clock=nxt.ts
    )
    assert len(intents) == 1
    assert intents[0].is_maker is False
    assert intents[0].meta.get("fill_kind") == "taker_gap"


def test_first_reclaim_only_same_utc_day():
    sig = _long_pdl_signal()
    hist = _history_with_levels(signal=sig)
    strat = LevelStack5m()
    strat.on_bar("BTCUSDT", hist, _book(90.4, ts=sig.ts), clock=sig.ts)
    assert strat._entries_today == 1
    # Pending expires without fill; same level later the same day is not re-armed.
    later = _c(LONDON + timedelta(hours=2), 90.2, 90.6, 89.4, 90.4)
    strat._pending.clear()
    strat.on_bar(
        "BTCUSDT", hist + [later], _book(later.close, ts=later.ts), clock=later.ts
    )
    assert "BTCUSDT" not in strat._pending
    assert strat._entries_today == 1


def test_eth_ignored_and_max_six_per_utc_day():
    sig = _long_pdl_signal()
    hist = _history_with_levels(signal=sig)
    strat = LevelStack5m(max_entries_per_day=6)
    book = _book(90.4, ts=sig.ts)
    assert strat.on_bar("ETHUSDT", hist, book, clock=sig.ts) == []
    # Six distinct support levels, one reclaim each.
    prices = [90.0, 89.5, 89.0, 88.5, 88.0, 87.5]
    for i, px in enumerate(prices):
        ts = LONDON + timedelta(minutes=5 * i)
        extra = hist[:-1] + [_c(ts, px + 0.2, px + 0.4, px - 0.3, px + 0.25)]
        # Inject a unique support so each count is a new first reclaim.
        extra.insert(
            0,
            _c(
                datetime(2026, 2, 15, 18, 0, tzinfo=UTC) + timedelta(minutes=5 * i),
                px,
                px + 0.1,
                px,
                px + 0.05,
            ),
        )
        strat._pending.clear()
        strat.on_bar("BTCUSDT", extra, _book(px + 0.3, ts=ts), clock=ts)
    assert strat._entries_today == 6
    extra_ts = LONDON + timedelta(minutes=40)
    extra = hist[:-1] + [_c(extra_ts, 86.2, 86.5, 85.7, 86.3)]
    extra.insert(0, _c(datetime(2026, 2, 15, 19, 0, tzinfo=UTC), 86.0, 86.1, 86.0, 86.05))
    strat._pending.clear()
    strat.on_bar("BTCUSDT", extra, _book(86.3, ts=extra_ts), clock=extra_ts)
    assert strat._entries_today == 6


def test_session_filter_blocks_asia():
    asia = datetime(2026, 2, 16, 3, 0, tzinfo=UTC)
    sig = _c(asia, 90.2, 90.6, 89.4, 90.4)
    hist = _history_with_levels(signal=sig)
    strat = LevelStack5m(session_filter=True)
    assert strat.on_bar("BTCUSDT", hist, _book(90.4, ts=sig.ts), clock=sig.ts) == []
    assert "BTCUSDT" not in strat._pending


def test_pending_cancelled_after_ny_close():
    sig = _long_pdl_signal()
    hist = _history_with_levels(signal=sig)
    strat = LevelStack5m(session_filter=True)
    strat.on_bar("BTCUSDT", hist, _book(90.4, ts=sig.ts), clock=sig.ts)
    assert "BTCUSDT" in strat._pending
    after = _c(datetime(2026, 2, 16, 20, 0, tzinfo=UTC), 90.2, 90.3, 89.99, 90.1)
    intents = strat.on_bar(
        "BTCUSDT", hist + [after], _book(after.close, ts=after.ts), clock=after.ts
    )
    assert intents == []
    assert "BTCUSDT" not in strat._pending


def test_live_place_order_still_locked():
    with pytest.raises(RuntimeError, match="LIVE ORDER PLACEMENT DISABLED"):
        MexcClientStub(execution_mode="paper").place_order(symbol="BTCUSDT")
    with pytest.raises(RuntimeError, match="LIVE ORDER PLACEMENT DISABLED"):
        MexcClientStub(execution_mode="live").place_order(symbol="BTCUSDT")
