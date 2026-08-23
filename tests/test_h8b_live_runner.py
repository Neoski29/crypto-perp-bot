"""H8b live runner — watch/arm, defer_until_topup, kill switches. No real orders."""

from __future__ import annotations

import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from crypto_perp_bot.config.settings import Settings
from crypto_perp_bot.execution.mexc_ccxt import MexcCcxtBroker
from crypto_perp_bot.live.caps import LIVE_SIGNAL, LIVE_STRATEGY_ID
from crypto_perp_bot.live.runner import (
    H8bLiveSession,
    live_h8b_strategy,
    reset_live_session_for_tests,
)
from crypto_perp_bot.market_data.live_public import LivePublicSnapshot
from crypto_perp_bot.models import Candle, OrderBookSnapshot, Side
from crypto_perp_bot.strategy_adapter.h8b_fib_15m import H8bFib15m
from tests.test_mexc_ccxt_broker import FakeExchange

UTC = timezone.utc
BASE = datetime(2026, 8, 23, 12, 0, tzinfo=UTC)


def _settings(td: str) -> Settings:
    return Settings(
        **{
            "DB_PATH": str(Path(td) / "live.db"),
            "EXECUTION_MODE": "paper",
            "MEXC_API_KEY": "",
            "MEXC_API_SECRET": "",
        }
    )


def _broker(ex: FakeExchange, *, live: bool = False) -> MexcCcxtBroker:
    return MexcCcxtBroker(
        api_key="k" if live else "",
        secret="s" if live else "",
        dry_run=not live,
        allow_live_orders=live,
        exchange=ex,
    )


def _session(td: str, ex: FakeExchange, *, live: bool = False) -> H8bLiveSession:
    reset_live_session_for_tests()
    return H8bLiveSession(
        settings=_settings(td),
        broker=_broker(ex, live=live),
        fetch_public=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no net")),
        allow_live_orders=live,
        dry_run=not live,
    )


def test_live_strategy_is_h8b_15m_maker_fees():
    strat = live_h8b_strategy()
    assert isinstance(strat, H8bFib15m)
    assert strat.name == LIVE_STRATEGY_ID
    assert strat.maker_fee == 0.0006
    assert strat.taker_fee == 0.0008
    assert strat.risk_pct == 0.02
    assert strat.leverage == 3.0
    assert strat.allow_hybrid_add is False
    assert strat.fill_on_signal is False


def test_watch_arm_no_create_order_at_76():
    with tempfile.TemporaryDirectory() as td:
        ex = FakeExchange()
        sess = _session(td, ex, live=False)
        sess.strategy._pending["BTCUSDT"] = {
            "side": Side.LONG,
            "fib618": 100_000.0,
            "fib786": 99_000.0,
            "stop_distance": 1000.0,
            "take_profit": 102_500.0,
            "signal_ts": BASE,
            "day": BASE.date(),
            "expected_edge_bps": 250.0,
        }
        sess.live_equity = 76.0
        sess.available_margin = 76.0
        out = sess._maybe_place_from_pending()
        assert out is not None
        assert out["approved"] is False
        assert out["status"] == "defer_until_topup"
        assert ex.created == []
        snap = sess.snapshot_extra()
        assert snap["signal"] == LIVE_SIGNAL
        assert snap["create_order_enabled"] is False
        assert snap["withdraw"] is False
        assert snap["can_enter"] is False
        ready = snap["entry_readiness"]
        assert ready["reason"] == "defer_until_topup"
        assert ready["avail"] == 76.0
        assert ready["equity"] == 76.0
        assert ready["equity_floor"] == 1000.0
        book = snap["computed_book"]
        assert book["equity"] == 76.0
        assert book["label"] == "live_fetch_balance"
        assert book["can_enter"] is False


def test_live_flag_still_defers_at_76_no_downsize():
    with tempfile.TemporaryDirectory() as td:
        ex = FakeExchange()
        sess = _session(td, ex, live=True)
        assert sess.broker.can_place_live() is True
        sess.strategy._pending["BTCUSDT"] = {
            "side": Side.LONG,
            "fib618": 100_000.0,
            "fib786": 99_000.0,
            "stop_distance": 1000.0,
            "take_profit": 102_500.0,
            "signal_ts": BASE,
            "day": BASE.date(),
            "expected_edge_bps": 250.0,
        }
        sess.live_equity = 76.0
        sess.available_margin = 76.0
        out = sess._maybe_place_from_pending()
        assert out["status"] == "defer_until_topup"
        assert out["placed"] is False
        assert ex.created == []


def test_places_full_2pct_after_balance_clears_gate():
    with tempfile.TemporaryDirectory() as td:
        ex = FakeExchange()
        sess = _session(td, ex, live=True)
        sess.strategy._pending["BTCUSDT"] = {
            "side": Side.LONG,
            "fib618": 100_000.0,
            "fib786": 98_000.0,
            "stop_distance": 2000.0,
            "take_profit": 105_000.0,
            "signal_ts": BASE,
            "day": BASE.date(),
            "expected_edge_bps": 500.0,
        }
        sess.live_equity = 1076.0
        sess.available_margin = 1076.0
        out = sess._maybe_place_from_pending()
        assert out["placed"] is True
        assert out["status"] == "approved"
        assert ex.created
        assert ex.created[0]["symbol"] == "BTC/USDT:USDT"
        assert ex.created[0]["type"] == "limit"
        assert sess.live_entries_today == 1
        # Second entry same day blocked
        sess.strategy._pending["BTCUSDT"] = dict(sess.strategy._pending.get("BTCUSDT") or {})
        sess.working_order_id = None
        # pending consumed — re-seed
        sess.strategy._pending["BTCUSDT"] = {
            "side": Side.SHORT,
            "fib618": 100_000.0,
            "fib786": 102_000.0,
            "stop_distance": 2000.0,
            "take_profit": 95_000.0,
            "signal_ts": BASE,
            "day": BASE.date(),
            "expected_edge_bps": 500.0,
        }
        out2 = sess._maybe_place_from_pending()
        assert out2["status"] == "max_1_per_utc_day"
        assert len(ex.created) == 1


def test_snapshot_can_enter_true_at_cleared_deposit():
    with tempfile.TemporaryDirectory() as td:
        ex = FakeExchange()
        sess = _session(td, ex, live=True)
        sess.live_equity = 1076.30
        sess.available_margin = 1076.30
        snap = sess.snapshot_extra()
        assert snap["can_enter"] is True
        assert snap["account_unlocked"] is True
        ready = snap["entry_readiness"]
        assert ready["can_enter"] is True
        assert ready["reason"] == "armed_awaiting_signal"
        assert ready["equity"] == 1076.30
        book = snap["computed_book"]
        assert book["equity"] == 1076.30
        assert book["avail"] == 1076.30
        assert book["can_enter"] is True
        assert book["status"] == "OPEN"
        assert book["label"] == "live_fetch_balance"


def test_tight_04pct_pending_undersizes_to_avail_not_global_defer():
    """Live ~$1324 full-2% margin vs ~$1076 avail: place reduced size, expose eff risk."""
    with tempfile.TemporaryDirectory() as td:
        ex = FakeExchange()
        sess = _session(td, ex, live=True)
        sess.strategy._pending["BTCUSDT"] = {
            "side": Side.LONG,
            "fib618": 100_000.0,
            "fib786": 99_600.0,
            "stop_distance": 400.0,
            "take_profit": 101_000.0,
            "signal_ts": BASE,
            "day": BASE.date(),
            "expected_edge_bps": 100.0,
        }
        sess.live_equity = 1076.30
        sess.available_margin = 1076.30
        out = sess._maybe_place_from_pending()
        assert out["placed"] is True
        assert out["status"] == "sized_to_avail_margin"
        assert out["size_model"] == "sized_to_avail_margin"
        assert out["risk_pct_effective"] < 0.02
        assert out["notional_usd"] == 1076.30 * 3.0
        assert out["size"] == out["notional_usd"] / 100_000.0
        assert ex.created
        assert ex.created[0]["amount"] == out["size"]
        assert out["order"]["risk_pct_effective"] == out["risk_pct_effective"]
        assert out["order"]["size"] == out["size"]
        snap = sess.snapshot_extra()
        # Place consumed the 1/UTC-day slot — account stays unlocked in last_gate.
        assert snap["last_gate"]["status"] == "sized_to_avail_margin"
        assert snap["last_gate"]["details"]["account_unlocked"] is True
        assert snap["last_place_receipt"]["risk_pct_effective"] < 0.02
        assert snap["last_place_receipt"]["size"] == out["size"]
        assert snap["entries_today"] == 1
        assert snap["entry_readiness"]["reason"] == "max_1_per_utc_day"


def test_places_full_2pct_receipt_exposes_size_and_eff_risk():
    with tempfile.TemporaryDirectory() as td:
        ex = FakeExchange()
        sess = _session(td, ex, live=True)
        sess.strategy._pending["BTCUSDT"] = {
            "side": Side.LONG,
            "fib618": 100_000.0,
            "fib786": 98_000.0,
            "stop_distance": 2000.0,
            "take_profit": 105_000.0,
            "signal_ts": BASE,
            "day": BASE.date(),
            "expected_edge_bps": 500.0,
        }
        sess.live_equity = 1076.0
        sess.available_margin = 1076.0
        out = sess._maybe_place_from_pending()
        assert out["placed"] is True
        assert out["status"] == "approved"
        assert out["size_model"] == "full_2pct"
        assert abs(out["risk_pct_effective"] - 0.02) < 1e-9
        assert out["size"] > 0
        assert out["notional_usd"] == out["size"] * 100_000.0
        assert ex.created[0]["amount"] == out["size"]


def test_skip_when_min_venue_size_cannot_fit():
    with tempfile.TemporaryDirectory() as td:
        ex = FakeExchange()
        sess = _session(td, ex, live=True)
        sess.strategy._pending["BTCUSDT"] = {
            "side": Side.LONG,
            "fib618": 100_000.0,
            "fib786": 99_600.0,
            "stop_distance": 400.0,
            "take_profit": 101_000.0,
            "signal_ts": BASE,
            "day": BASE.date(),
            "expected_edge_bps": 100.0,
        }
        sess.live_equity = 1076.30
        sess.available_margin = 1.0
        out = sess._maybe_place_from_pending()
        assert out["placed"] is False
        assert out["status"] == "skip_insufficient_margin"
        assert ex.created == []
        snap = sess.snapshot_extra()
        assert snap["can_enter"] is True
        assert snap["entry_readiness"]["pending_skip"] == "skip_insufficient_margin"


def test_pause_and_flatten_kill_switches():
    with tempfile.TemporaryDirectory() as td:
        ex = FakeExchange()
        ex.open_orders = [{"id": "7"}]
        ex.positions = [{"contracts": 0.01, "side": "long"}]
        sess = _session(td, ex, live=True)
        paused = sess.pause("test pause")
        assert paused["paused"] is True
        assert sess.kill.halted is True
        flat = sess.flatten("test flatten")
        assert flat["withdraw"] is False
        assert ex.cancelled
        assert sess.kill.halted is True


def test_daily_kill_flattens():
    with tempfile.TemporaryDirectory() as td:
        ex = FakeExchange()
        ex.positions = [{"contracts": 0.01, "side": "long"}]
        sess = _session(td, ex, live=True)
        sess.live_equity = 96.9
        sess.day_start_equity = 100.0
        assert sess._check_daily_kill() is True
        assert sess.pause_kind == "daily_kill"
        assert sess.kill.halted is True
        assert ex.created  # reduce-only


def test_snapshot_includes_live_book_fields():
    with tempfile.TemporaryDirectory() as td:
        ex = FakeExchange()
        ex.positions = [
            {
                "symbol": "BTC/USDT:USDT",
                "side": "long",
                "contracts": 0.01,
                "entryPrice": 100_000.0,
                "markPrice": 100_200.0,
                "unrealizedPnl": 2.0,
                "leverage": 3,
            }
        ]
        ex.trades = [
            {
                "symbol": "BTC/USDT:USDT",
                "side": "sell",
                "datetime": "2026-08-23T12:00:00.000Z",
                "info": {"profit": "3.5"},
            }
        ]
        ex.balance = {"USDT": {"free": 1076.3, "used": 0.0, "total": 1076.3}}
        sess = _session(td, ex, live=True)
        sess.live_equity = 1076.3
        sess.available_margin = 1076.3
        sess.day_start_equity = 1000.0
        sess.want_running = True
        sess.loop_running = True
        book = sess.dashboard_snapshot()
        assert book["equity"] == 1076.3
        assert book["profit_today"] == 76.3
        assert book["open_trades"][0]["symbol"] == "BTCUSDT"
        assert book["open_trades"][0]["side"] == "long"
        assert book["open_trades"][0]["upnl"] == 2.0
        assert book["recent_fills"][0]["pnl"] == 3.5
        assert book["open_trades"][0]["entry"] == 100_000.0
        assert "entry" in book["recent_fills"][0]
        assert "exit" in book["recent_fills"][0]
        assert "opened_at" in book["recent_fills"][0]
        assert "closed_at" in book["recent_fills"][0]
        assert book["equity_curve"][-1] == 1076.3


def test_step_arms_without_replay():
    candles = []
    for i in range(5):
        ts = BASE + timedelta(minutes=5 * i)
        candles.append(
            Candle(
                symbol="BTCUSDT",
                ts=ts,
                open=100.0,
                high=100.2,
                low=99.8,
                close=100.0,
                volume=1.0,
            )
        )
    book = OrderBookSnapshot(
        symbol="BTCUSDT",
        bid=99.99,
        ask=100.01,
        bid_depth_10bps_usd=200_000,
        ask_depth_10bps_usd=200_000,
        volume_24h_usd=1e9,
        ts=candles[-1].ts,
    )
    snap = LivePublicSnapshot(
        symbol="BTCUSDT",
        venue="binance_usdm",
        venue_label="test",
        candles_5m=candles,
        book=book,
        funding=[],
        last_closed_ts=candles[-1].ts,
        fetched_at=candles[-1].ts,
        notes=[],
    )
    with tempfile.TemporaryDirectory() as td:
        ex = FakeExchange()
        sess = _session(td, ex, live=False)
        sess.live_equity = 76.0
        sess.available_margin = 76.0
        first = sess.step(snap)
        assert first.get("armed") is True
        assert ex.created == []
        second = sess.step(snap)
        assert second.get("processed") == 0
