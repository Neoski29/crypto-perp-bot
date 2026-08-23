"""H8b live paper session — persist, pause, exit, no demo seed, LIVE locked."""

from __future__ import annotations

import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from crypto_perp_bot.config.settings import Settings
from crypto_perp_bot.dashboard.server import _snapshot, start_h8b_paper
from crypto_perp_bot.execution.mexc_stub import MexcClientStub
from crypto_perp_bot.market_data.historical import FundingStamp
from crypto_perp_bot.market_data.live_public import LivePublicSnapshot
from crypto_perp_bot.models import Candle, OrderBookSnapshot, Side
from crypto_perp_bot.paper_live import H8bPaperSession, h8b_paper_settings, reset_session_for_tests
from crypto_perp_bot.strategy_adapter.h8b_fib_15m import H8B_MAKER_FEE, H8B_TAKER_FEE, fib_entry_stop

UTC = timezone.utc
BASE = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)


def _c(i: int, o: float, h: float, l: float, c: float) -> Candle:
    return Candle(
        symbol="BTCUSDT",
        ts=BASE + timedelta(minutes=5 * i),
        open=o,
        high=h,
        low=l,
        close=c,
        volume=10.0,
    )


def _grind_up(n_5m: int, lo: float = 100.0, hi: float = 110.0) -> list[Candle]:
    bars = []
    for i in range(n_5m):
        px = lo + (hi - lo) * i / max(n_5m - 1, 1)
        bars.append(_c(i, px, px + 0.15, px - 0.15, px))
    return bars


def _snap(candles: list[Candle], *, venue="binance_usdm") -> LivePublicSnapshot:
    last = candles[-1]
    mid = last.close
    half = mid * 0.00005
    book = OrderBookSnapshot(
        symbol="BTCUSDT",
        bid=mid - half,
        ask=mid + half,
        bid_depth_10bps_usd=200_000,
        ask_depth_10bps_usd=200_000,
        volume_24h_usd=1e9,
        funding_rate=0.0,
        ts=last.ts,
    )
    return LivePublicSnapshot(
        symbol="BTCUSDT",
        venue=venue,
        venue_label="Binance USDM public 5m (BTCUSDT.P)",
        candles_5m=candles,
        book=book,
        funding=[],
        last_closed_ts=last.ts,
        fetched_at=last.ts,
        notes=[],
    )


def _session(td: str) -> H8bPaperSession:
    reset_session_for_tests()
    settings = h8b_paper_settings(
        Settings(**{"DB_PATH": str(Path(td) / "paper.db"), "PAPER_EQUITY": 1000.0})
    )
    return H8bPaperSession(settings=settings)


def test_h8b_fees_and_settings():
    s = h8b_paper_settings()
    assert s.execution_mode == "paper"
    assert s.maker_fee == pytest.approx(H8B_MAKER_FEE)
    assert s.taker_fee == pytest.approx(H8B_TAKER_FEE)
    assert s.max_risk_pct == pytest.approx(0.02)


def test_first_step_arms_without_replay():
    with tempfile.TemporaryDirectory() as td:
        sess = _session(td)
        candles = _grind_up(150)
        out = sess.step(_snap(candles))
        assert out.get("armed") is True
        assert sess.bot.matcher.positions == {}
        assert sess.bot.store.closed_trade_count() == 0
        # Second step with no new bar processes 0
        out2 = sess.step(_snap(candles))
        assert out2.get("processed") == 0


def test_catchup_can_arm_pending_and_fill():
    with tempfile.TemporaryDirectory() as td:
        sess = _session(td)
        hist = _grind_up(144)
        # Arm on first 144 (no signal yet)
        sess.step(_snap(hist))
        from crypto_perp_bot.strategy_adapter.h8b_fib_15m import resample_utc_15m, swing_high_low

        sw = swing_high_low(resample_utc_15m(hist))
        assert sw is not None
        entry, stop = fib_entry_stop(sw[0], sw[1], Side.LONG)
        sig = hist + [
            _c(144, entry + 0.4, entry + 0.6, entry + 0.2, entry + 0.3),
            _c(145, entry + 0.3, entry + 0.35, entry - 0.05, entry + 0.1),
            _c(146, entry + 0.1, entry + 0.5, entry - 0.02, entry + 0.35),
        ]
        sess.step(_snap(sig))
        assert "BTCUSDT" in sess.bot.strategy._pending
        fill_bar = sig + [_c(147, entry + 0.2, entry + 0.25, entry - 0.01, entry + 0.05)]
        sess.step(_snap(fill_bar))
        assert "BTCUSDT" in sess.bot.matcher.positions
        pos = sess.bot.matcher.positions["BTCUSDT"]
        assert pos.side == Side.LONG
        assert pos.leverage == pytest.approx(3.0)


def test_pause_resume_and_persist_pending():
    with tempfile.TemporaryDirectory() as td:
        sess = _session(td)
        hist = _grind_up(144)
        sess.step(_snap(hist))
        from crypto_perp_bot.strategy_adapter.h8b_fib_15m import resample_utc_15m, swing_high_low

        sw = swing_high_low(resample_utc_15m(hist))
        entry, _ = fib_entry_stop(sw[0], sw[1], Side.LONG)
        sig = hist + [
            _c(144, entry + 0.4, entry + 0.6, entry + 0.2, entry + 0.3),
            _c(145, entry + 0.3, entry + 0.35, entry - 0.05, entry + 0.1),
            _c(146, entry + 0.1, entry + 0.5, entry - 0.02, entry + 0.35),
        ]
        sess.step(_snap(sig))
        sess.persist_session()
        paused = sess.pause()
        assert paused["paused"] is True
        assert sess.bot.kill.halted
        sess.resume()
        assert sess.bot.kill.halted is False

        # Reload a new session from the same DB
        settings = sess.settings
        sess.want_running = False
        sess.stop_loop()
        reset_session_for_tests()
        sess2 = H8bPaperSession(settings=settings)
        assert sess2.bot.strategy._entries_today == 1
        assert "BTCUSDT" in sess2.bot.strategy._pending


def test_exit_closes_paper_only():
    with tempfile.TemporaryDirectory() as td:
        sess = _session(td)
        hist = _grind_up(144)
        sess.step(_snap(hist))
        from crypto_perp_bot.strategy_adapter.h8b_fib_15m import resample_utc_15m, swing_high_low

        sw = swing_high_low(resample_utc_15m(hist))
        entry, _ = fib_entry_stop(sw[0], sw[1], Side.LONG)
        path = hist + [
            _c(144, entry + 0.4, entry + 0.6, entry + 0.2, entry + 0.3),
            _c(145, entry + 0.3, entry + 0.35, entry - 0.05, entry + 0.1),
            _c(146, entry + 0.1, entry + 0.5, entry - 0.02, entry + 0.35),
            _c(147, entry + 0.2, entry + 0.25, entry - 0.01, entry + 0.05),
        ]
        sess.step(_snap(hist))
        sess.step(_snap(path[:-1]))
        sess.step(_snap(path))
        assert sess.bot.matcher.positions
        out = sess.exit_position("BTCUSDT")
        assert out["ok"] is True
        assert "BTCUSDT" not in sess.bot.matcher.positions
        assert sess.bot.store.closed_trade_count() >= 1


def test_funding_applied_on_open_notional():
    with tempfile.TemporaryDirectory() as td:
        sess = _session(td)
        hist = _grind_up(144)
        sess.step(_snap(hist))
        from crypto_perp_bot.strategy_adapter.h8b_fib_15m import resample_utc_15m, swing_high_low

        sw = swing_high_low(resample_utc_15m(hist))
        entry, _ = fib_entry_stop(sw[0], sw[1], Side.LONG)
        path = hist + [
            _c(144, entry + 0.4, entry + 0.6, entry + 0.2, entry + 0.3),
            _c(145, entry + 0.3, entry + 0.35, entry - 0.05, entry + 0.1),
            _c(146, entry + 0.1, entry + 0.5, entry - 0.02, entry + 0.35),
            _c(147, entry + 0.2, entry + 0.25, entry - 0.01, entry + 0.05),
        ]
        sess.step(_snap(path[:-1]))
        sess.step(_snap(path))
        eq_before = sess.bot.equity
        pos = sess.bot.matcher.positions["BTCUSDT"]
        notional = abs(pos.avg_entry * pos.total_size)
        stamp = FundingStamp(ts=path[-1].ts + timedelta(minutes=1), rate=0.001)
        later = path + [_c(148, entry + 0.1, entry + 0.2, entry, entry + 0.1)]
        snap = _snap(later)
        snap.funding = [stamp]
        sess.step(snap)
        # stamp is after last processed clock on fill bar; applied when clock reaches later bar
        assert sess.bot.equity == pytest.approx(eq_before - notional * 0.001, rel=1e-6)


def test_dashboard_snapshot_labels(monkeypatch):
    with tempfile.TemporaryDirectory() as td:
        reset_session_for_tests()
        settings = h8b_paper_settings(
            Settings(**{"DB_PATH": str(Path(td) / "d.db"), "PAPER_EQUITY": 1000.0})
        )
        sess = H8bPaperSession(settings=settings)
        monkeypatch.setattr("crypto_perp_bot.dashboard.server.get_session", lambda: sess)
        monkeypatch.setattr(
            "crypto_perp_bot.paper_live.fetch_live_public",
            lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no net")),
        )
        # start() will launch a thread that may error on fetch — that's ok
        out = start_h8b_paper()
        assert out["live_locked"] is True
        assert out["paper"] is True
        snap = _snapshot()
        assert snap["strategy"] == "H8b"
        assert snap["live_locked"] is True
        assert snap["paper"] is True
        book = snap["computed_book"]
        assert book["can_enter"] is False
        assert book["reason"] == "defer_until_topup"
        assert book["status"] == "BLOCKED"
        assert abs(float(book["margin_need"]) - 126.67) < 0.1
        assert book["avail"] == 76.0
        assert book["min_1ctr_notional"] == 7.7
        sess.want_running = False
        sess.stop_loop()
        reset_session_for_tests()


def test_stub_never_places():
    stub = MexcClientStub("paper")
    with pytest.raises(RuntimeError):
        stub.place_order()
