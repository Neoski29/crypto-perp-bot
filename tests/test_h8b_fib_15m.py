"""H8b fib-hold 15m — formula, reclaim, skips, pending limit, no lookahead."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from crypto_perp_bot.execution.fills import plan_limit_mid_fill
from crypto_perp_bot.execution.mexc_stub import MexcClientStub
from crypto_perp_bot.models import Candle, IntentAction, OrderBookSnapshot, Side
from crypto_perp_bot.strategy_adapter import build_strategy
from crypto_perp_bot.strategy_adapter.h8b_fib_15m import (
    FIB_618,
    FIB_786,
    H8bFib15m,
    edge_below_fee_floor,
    fib_entry_stop,
    is_15m_bar_close,
    long_reclaim,
    resample_utc_15m,
    short_reclaim,
    stop_too_tight,
    swing_high_low,
    swing_window,
)

UTC = timezone.utc
BASE = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)


def _c(i: int, o: float, h: float, l: float, c: float, symbol="BTCUSDT") -> Candle:
    return Candle(
        symbol=symbol,
        ts=BASE + timedelta(minutes=5 * i),
        open=o,
        high=h,
        low=l,
        close=c,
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


def _grind_up(n_5m: int, lo: float = 100.0, hi: float = 110.0) -> list[Candle]:
    bars: list[Candle] = []
    for i in range(n_5m):
        px = lo + (hi - lo) * i / max(n_5m - 1, 1)
        bars.append(_c(i, px, px + 0.15, px - 0.15, px))
    return bars


def _long_setup_bars() -> tuple[list[Candle], float, float]:
    """48×15m upswing 100→110, then reclaim 15m tagging fib618."""
    hist = _grind_up(144, 100.0, 110.0)
    swing_hi, swing_lo = 110.15, 99.85
    entry, stop = fib_entry_stop(swing_hi, swing_lo, Side.LONG)
    # Use exact window swing after resample for asserts in tests that need it
    bars_15 = resample_utc_15m(hist)
    sw = swing_high_low(bars_15)
    assert sw is not None
    entry, stop = fib_entry_stop(sw[0], sw[1], Side.LONG)
    # Signal 15m at 12:00 / 12:05 / 12:10 — tag 618, close above
    i0 = 144
    hist.append(_c(i0, entry + 0.4, entry + 0.6, entry + 0.2, entry + 0.3))
    hist.append(_c(i0 + 1, entry + 0.3, entry + 0.35, entry - 0.05, entry + 0.1))
    hist.append(_c(i0 + 2, entry + 0.1, entry + 0.5, entry - 0.02, entry + 0.35))
    return hist, entry, stop


def test_registry_and_fib_formula():
    s = build_strategy("h8b_fib_15m", leverage=3.0, risk_pct=0.02)
    assert isinstance(s, H8bFib15m)
    assert s.display_name == "H8b"
    e, st = fib_entry_stop(110.0, 100.0, Side.LONG)
    assert e == pytest.approx(110.0 - FIB_618 * 10.0)
    assert st == pytest.approx(110.0 - FIB_786 * 10.0)
    assert st < e
    e2, st2 = fib_entry_stop(110.0, 100.0, Side.SHORT)
    assert e2 == pytest.approx(100.0 + FIB_618 * 10.0)
    assert st2 == pytest.approx(100.0 + FIB_786 * 10.0)
    assert st2 > e2


def test_utc_15m_and_swing_excludes_signal():
    bars = _grind_up(147)
    out = resample_utc_15m(bars)
    assert len(out) == 49
    assert is_15m_bar_close(out[-1].ts)
    window = swing_window(out)
    assert len(window) == 48
    assert window[-1].ts != out[-1].ts


def test_reclaim_and_skips():
    e, st = fib_entry_stop(110.0, 100.0, Side.LONG)
    sig = _c(0, e + 0.2, e + 0.4, e - 0.1, e + 0.3)
    assert long_reclaim(sig, e, st)
    assert not long_reclaim(_c(0, e + 1, e + 1.2, e + 0.8, e + 1), e, st)  # never tagged
    assert short_reclaim(_c(0, e - 0.2, e + 0.1, e - 0.4, e - 0.3), e, st + 2)
    assert stop_too_tight(100.0, 99.7)  # 0.3% < 0.4%
    assert not stop_too_tight(100.0, 99.4)
    assert edge_below_fee_floor(100.0, 99.96)  # 2.5R of 4bp < 14bp
    assert not edge_below_fee_floor(100.0, 99.4)


def test_signal_then_later_maker_fill_no_lookahead():
    hist, entry, stop = _long_setup_bars()
    strat = H8bFib15m()
    book = _book(entry + 0.4, ts=hist[-1].ts)
    # Signal 5m (:10) — pending only, no OPEN
    intents = strat.on_bar("BTCUSDT", hist, book, clock=hist[-1].ts)
    assert intents == []
    assert "BTCUSDT" in strat._pending
    assert strat._entries_today == 1

    # Same bar again still no fill
    intents = strat.on_bar("BTCUSDT", hist, book, clock=hist[-1].ts)
    assert intents == []

    # Next 5m touches fib618 → maker OPEN
    nxt = _c(147, entry + 0.2, entry + 0.25, entry - 0.01, entry + 0.05)
    hist2 = hist + [nxt]
    book2 = _book(nxt.close, ts=nxt.ts)
    intents = strat.on_bar("BTCUSDT", hist2, book2, clock=nxt.ts)
    assert len(intents) == 1
    intent = intents[0]
    assert intent.action == IntentAction.OPEN
    assert intent.side == Side.LONG
    assert intent.is_maker is True
    assert intent.limit_price == pytest.approx(entry, rel=1e-9)
    assert intent.stop_price == pytest.approx(stop, rel=1e-6)
    assert "BTCUSDT" not in strat._pending


def test_fill_on_signal_maker_open_on_reclaim():
    hist, entry, stop = _long_setup_bars()
    strat = H8bFib15m(fill_on_signal=True)
    book = _book(entry + 0.4, ts=hist[-1].ts)
    intents = strat.on_bar("BTCUSDT", hist, book, clock=hist[-1].ts)
    assert len(intents) == 1
    intent = intents[0]
    assert intent.action == IntentAction.OPEN
    assert intent.is_maker is True
    assert intent.limit_price == pytest.approx(entry, rel=1e-9)
    assert intent.stop_price == pytest.approx(stop, rel=1e-6)
    assert intent.meta.get("fill_on_signal") is True
    assert "BTCUSDT" not in strat._pending


def test_eth_ignored_and_one_entry_per_day():
    hist, entry, _stop = _long_setup_bars()
    strat = H8bFib15m()
    book = _book(entry + 0.4, ts=hist[-1].ts)
    assert strat.on_bar("ETHUSDT", hist, book, clock=hist[-1].ts) == []
    strat.on_bar("BTCUSDT", hist, book, clock=hist[-1].ts)
    assert strat._entries_today == 1
    # Another 15m close same UTC day cannot arm a second limit
    extra = hist + [_c(147, entry + 1, entry + 1.1, entry + 0.9, entry + 1.0)]
    extra += [_c(148, entry + 1, entry + 1.1, entry + 0.9, entry + 1.0)]
    extra += [_c(149, entry + 1, entry + 1.1, entry + 0.9, entry + 1.0)]
    strat.on_bar("BTCUSDT", extra, _book(entry + 1, ts=extra[-1].ts), clock=extra[-1].ts)
    assert strat._entries_today == 1
    assert len(strat._pending) == 1


def test_limit_price_maker_and_unfilled():
    book = _book(100.0)
    limit = 99.5
    touched = Candle(
        symbol="BTCUSDT",
        ts=BASE,
        open=100.0,
        high=100.2,
        low=99.4,
        close=99.8,
        volume=1,
    )
    plan = plan_limit_mid_fill(
        Side.LONG, book, touched, want_maker=True, limit_price=limit, require_touch=True
    )
    assert plan.filled and plan.is_maker
    assert plan.price == pytest.approx(limit)

    miss = Candle(
        symbol="BTCUSDT",
        ts=BASE,
        open=100.0,
        high=100.4,
        low=99.8,
        close=100.1,
        volume=1,
    )
    plan2 = plan_limit_mid_fill(
        Side.LONG, book, miss, want_maker=True, limit_price=limit, require_touch=True
    )
    assert plan2.filled is False
    assert plan2.reason == "limit_not_touched"


def test_gap_through_taker():
    book = _book(99.0)
    limit = 100.0
    bar = Candle(
        symbol="BTCUSDT",
        ts=BASE,
        open=99.2,
        high=99.4,
        low=98.8,
        close=99.1,
        volume=1,
    )
    plan = plan_limit_mid_fill(
        Side.LONG,
        book,
        bar,
        want_maker=True,
        prev_close=100.2,
        limit_price=limit,
        require_touch=True,
    )
    assert plan.filled is True
    assert plan.is_maker is False
    assert plan.reason == "gap_through_taker"


def test_live_place_order_still_locked():
    with pytest.raises(RuntimeError, match="LIVE ORDER PLACEMENT DISABLED"):
        MexcClientStub(execution_mode="paper").place_order(symbol="BTCUSDT")
    with pytest.raises(RuntimeError, match="LIVE ORDER PLACEMENT DISABLED"):
        MexcClientStub(execution_mode="live").place_order(symbol="BTCUSDT")


def test_mexc_api_fee_override_does_not_change_other_knobs():
    s = build_strategy(
        "h8b_fib_15m",
        leverage=3.0,
        risk_pct=0.02,
        maker_fee=0.0006,
        taker_fee=0.0008,
    )
    assert isinstance(s, H8bFib15m)
    assert s.maker_fee == pytest.approx(0.0006)
    assert s.taker_fee == pytest.approx(0.0008)
    assert s.tp_r == pytest.approx(2.5)
    assert s.time_stop_minutes == 90
    assert s.max_entries_per_day == 1
    assert s.risk_pct == pytest.approx(0.02)
    assert s.min_stop_pct == pytest.approx(0.004)
    assert s.allow_hybrid_add is False


def test_taker_stop_exit_applies_optional_1bp_slip():
    from crypto_perp_bot.execution.paper import PaperMatcher
    from crypto_perp_bot.models import Position, PositionLeg
    from crypto_perp_bot.risk_engine.engine import RiskEngine

    risk = RiskEngine(maker_fee=0.0006, taker_fee=0.0008)
    matcher = PaperMatcher(risk, maker_fee=0.0006, taker_fee=0.0008, exit_slip_bp=0.0001)
    matcher.positions["BTCUSDT"] = Position(
        symbol="BTCUSDT",
        side=Side.LONG,
        leverage=3.0,
        legs=[PositionLeg(entry_price=100.0, size=1.0, stop_price=99.0)],
        trail_stop=99.0,
    )
    book = _book(100.0, spread_bps=2.0)
    fill = matcher.close_position("BTCUSDT", book)
    assert fill is not None
    assert fill.is_maker is False
    assert fill.price == pytest.approx(book.bid * 0.9999)
    assert fill.fee == pytest.approx(fill.price * 1.0 * 0.0008)


def test_state_roundtrip():
    hist, entry, _ = _long_setup_bars()
    a = H8bFib15m()
    a.on_bar("BTCUSDT", hist, _book(entry + 0.3, ts=hist[-1].ts), clock=hist[-1].ts)
    raw = a.export_state()
    b = H8bFib15m()
    b.import_state(raw)
    assert b._entries_today == 1
    assert "BTCUSDT" in b._pending
    assert b._pending["BTCUSDT"]["fib618"] == pytest.approx(a._pending["BTCUSDT"]["fib618"])
