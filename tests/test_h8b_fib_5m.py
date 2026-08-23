"""H8b fib-hold 5m — 48×5m swing, reclaim, pending limit, no lookahead, LIVE locked."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from crypto_perp_bot.execution.mexc_stub import MexcClientStub
from crypto_perp_bot.metrics.lean_gate import evaluate_lean_gate, is_death_miracle
from crypto_perp_bot.models import Candle, IntentAction, OrderBookSnapshot, Side
from crypto_perp_bot.strategy_adapter import build_strategy
from crypto_perp_bot.strategy_adapter.h8b_fib_15m import fib_entry_stop, swing_high_low
from crypto_perp_bot.strategy_adapter.h8b_fib_5m import (
    H8bFib5m,
    SWING_BARS_5M,
    is_5m_bar_close,
    swing_window_5m,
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
    hist = _grind_up(SWING_BARS_5M, 100.0, 110.0)
    sw = swing_high_low(hist)
    assert sw is not None
    entry, stop = fib_entry_stop(sw[0], sw[1], Side.LONG)
    i0 = SWING_BARS_5M
    hist.append(_c(i0, entry + 0.1, entry + 0.5, entry - 0.02, entry + 0.35))
    return hist, entry, stop


def test_registry_and_5m_clock():
    s = build_strategy("h8b_fib_5m", leverage=3.0, risk_pct=0.02, max_entries_per_day=6)
    assert isinstance(s, H8bFib5m)
    assert s.display_name == "H8b-5m"
    assert s.max_entries_per_day == 6
    assert is_5m_bar_close(BASE)
    assert is_5m_bar_close(BASE + timedelta(minutes=5))
    assert not is_5m_bar_close(BASE + timedelta(minutes=1))


def test_swing_excludes_signal_bar():
    bars = _grind_up(SWING_BARS_5M + 1)
    window = swing_window_5m(bars)
    assert len(window) == SWING_BARS_5M
    assert window[-1].ts != bars[-1].ts


def test_signal_then_later_maker_fill_no_lookahead():
    hist, entry, stop = _long_setup_bars()
    strat = H8bFib5m()
    book = _book(entry + 0.4, ts=hist[-1].ts)
    intents = strat.on_bar("BTCUSDT", hist, book, clock=hist[-1].ts)
    assert intents == []
    assert "BTCUSDT" in strat._pending
    assert strat._entries_today == 1

    intents = strat.on_bar("BTCUSDT", hist, book, clock=hist[-1].ts)
    assert intents == []

    nxt = _c(SWING_BARS_5M + 1, entry + 0.2, entry + 0.25, entry - 0.01, entry + 0.05)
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
    assert intent.meta.get("tf") == "5m"
    assert "BTCUSDT" not in strat._pending


def test_eth_ignored_and_one_entry_per_day_default():
    hist, entry, _stop = _long_setup_bars()
    strat = H8bFib5m()
    book = _book(entry + 0.4, ts=hist[-1].ts)
    assert strat.on_bar("ETHUSDT", hist, book, clock=hist[-1].ts) == []
    strat.on_bar("BTCUSDT", hist, book, clock=hist[-1].ts)
    assert strat._entries_today == 1
    extra = hist + [_c(SWING_BARS_5M + 1, entry + 1, entry + 1.1, entry + 0.9, entry + 1.0)]
    strat.on_bar("BTCUSDT", extra, _book(entry + 1, ts=extra[-1].ts), clock=extra[-1].ts)
    assert strat._entries_today == 1
    assert len(strat._pending) == 1


def test_max_six_entries_per_utc_day():
    hist, entry, _ = _long_setup_bars()
    strat = H8bFib5m(max_entries_per_day=6)
    for k in range(6):
        i = SWING_BARS_5M + k
        bars = hist[:-1] + [_c(i, entry + 0.1, entry + 0.5, entry - 0.02, entry + 0.35)]
        strat._pending.clear()
        strat.on_bar(
            "BTCUSDT", bars, _book(entry + 0.4, ts=bars[-1].ts), clock=bars[-1].ts
        )
    assert strat._entries_today == 6
    extra = hist[:-1] + [
        _c(SWING_BARS_5M + 20, entry + 0.1, entry + 0.5, entry - 0.02, entry + 0.35)
    ]
    strat._pending.clear()
    strat.on_bar(
        "BTCUSDT", extra, _book(entry + 0.4, ts=extra[-1].ts), clock=extra[-1].ts
    )
    assert strat._entries_today == 6


def test_live_place_order_still_locked():
    with pytest.raises(RuntimeError, match="LIVE ORDER PLACEMENT DISABLED"):
        MexcClientStub(execution_mode="paper").place_order(symbol="BTCUSDT")
    with pytest.raises(RuntimeError, match="LIVE ORDER PLACEMENT DISABLED"):
        MexcClientStub(execution_mode="live").place_order(symbol="BTCUSDT")


def test_lean_gate_pass_and_death_miracle():
    eq = [1000.0, 1010.0, 1020.0, 1040.0]
    pnls = [10.0] * 12 + [8.0] * 8 + [-5.0] * 5
    # pad so top1 ≤ 25%
    g = evaluate_lean_gate(
        equity_start=1000.0,
        equity_end=1040.0,
        pnls=pnls,
        profit_factor=2.0,
        max_dd_pct=0.05,
        equity_curve=eq,
    )
    assert g["unlocks_live"] is False
    assert g["checks"]["net_plus"]
    assert g["checks"]["trades_ge_20"]
    miracle = is_death_miracle([ -50.0, -50.0, 120.0], [1000, 950, 900, 1020], start_equity=1000.0)
    assert miracle is True
