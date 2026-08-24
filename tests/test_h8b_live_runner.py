"""H8b live runner — watch/arm, defer_until_topup, kill switches. No real orders."""

from __future__ import annotations

import json
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from crypto_perp_bot.config.settings import Settings
from crypto_perp_bot.execution.mexc_ccxt import MexcCcxtBroker
from crypto_perp_bot.live.caps import (
    LIVE_GATE_REV,
    LIVE_MAX_LEVERAGE,
    LIVE_RISK_PCT,
    LIVE_SIGNAL,
    LIVE_SIZE_MODEL,
    LIVE_STRATEGY_ID,
)
from crypto_perp_bot.live.runner import (
    SESSION_META_KEY,
    H8bLiveSession,
    live_h8b_strategy,
    reset_live_session_for_tests,
)
from crypto_perp_bot.persistence.store import Store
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


# The literal last_gate the Toronto process was still serving after PR#16.
TORONTO_STALE_GATE = {
    "approved": False,
    "status": "skip_insufficient_margin",
    "reason": (
        "required_margin_for_2pct 1323.90 > available 1076.30 "
        "— skip this signal (no margin-cap / no 1.2% undersize)"
    ),
    "notional_usd": 3971.69,
    "required_margin": 1323.90,
    "available_margin": 1076.30,
    "equity": 1076.30,
    "leverage": 3.0,
    "stop_pct": 0.00401986773,
    "risk_pct": 0.02,
    "size_model": "full_2pct",
}


def _seed_stale_session(td: str) -> None:
    """Persist a pre-undersize gate packet the way the old build left it."""
    store = Store(str(Path(td) / "live.db"))
    store.set_meta(
        SESSION_META_KEY,
        json.dumps(
            {
                "want_running": True,
                "venue": "binance_usdm",
                "last_error": (
                    "mexc GET https://api.mexc.com/api/v1/private/account/assets"
                ),
                "live_entries_today": 0,
                "last_gate": dict(TORONTO_STALE_GATE),
            }
        ),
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


def test_stale_pre_undersize_last_gate_is_not_replayed():
    """Toronto split: caps said undersize, last_gate still served the old skip."""
    with tempfile.TemporaryDirectory() as td:
        _seed_stale_session(td)
        ex = FakeExchange()
        ex.balance = {"USDT": {"free": 1076.30, "used": 0.0, "total": 1076.30}}
        sess = _session(td, ex, live=True)
        # The old packet is recognised as foreign and dropped, not surfaced.
        assert sess.last_gate is None
        dropped = sess.dropped_stale_gate
        assert dropped is not None
        assert dropped["status"] == "skip_insufficient_margin"
        assert "no margin-cap" in dropped["reason"]
        assert dropped["gate_rev"] is None
        assert dropped["expected_gate_rev"] == LIVE_GATE_REV

        sess.live_equity = 1076.30
        sess.available_margin = 1076.30
        snap = sess.snapshot_extra()
        assert snap["last_gate"] is None
        assert snap["gate_rev"] == LIVE_GATE_REV
        assert snap["dropped_stale_gate"]["status"] == "skip_insufficient_margin"
        # entries_today=0 and no signal: the preview is what the operator reads.
        preview = snap["gate_preview"]
        assert preview["approved"] is True
        assert preview["status"] == "sized_to_avail_margin"
        assert preview["gate_rev"] == LIVE_GATE_REV
        assert preview["caps_size_model"] == LIVE_SIZE_MODEL
        assert preview["margin_cap_downsize"] is True
        assert preview["pending_setup"] is False
        assert abs(preview["notional_usd"] - 1076.30 * 3.0) < 1e-9
        assert 0.0 < preview["risk_pct_effective"] < LIVE_RISK_PCT
        assert preview["leverage"] == LIVE_MAX_LEVERAGE
        # And the readiness row no longer reports a null model.
        assert snap["entry_readiness"]["size_model"] == LIVE_SIZE_MODEL


def test_gate_preview_undersizes_the_1324_vs_1076_pending_setup():
    """Same setup as the live skip, read through the runner with no place."""
    with tempfile.TemporaryDirectory() as td:
        ex = FakeExchange()
        sess = _session(td, ex, live=True)
        stop = 100_000.0 * (1.0 - 0.00401986773)
        sess.strategy._pending["BTCUSDT"] = {
            "side": Side.LONG,
            "fib618": 100_000.0,
            "fib786": stop,
            "stop_distance": 100_000.0 - stop,
            "take_profit": 101_000.0,
            "signal_ts": BASE,
            "day": BASE.date(),
            "expected_edge_bps": 100.0,
        }
        sess.live_equity = 1076.30
        sess.available_margin = 1076.30
        preview = sess.gate_preview()
        print(
            "\nRUNNER PREVIEW approved=%s status=%s contracts=%.6f notional=$%.2f "
            "required_margin=$%.2f eff_risk_pct=%.4f%%"
            % (
                preview["approved"],
                preview["status"],
                preview["size"],
                preview["notional_usd"],
                preview["required_margin"],
                preview["risk_pct_effective"] * 100.0,
            )
        )
        assert preview["approved"] is True
        assert preview["status"] == "sized_to_avail_margin"
        assert preview["pending_setup"] is True
        assert abs(preview["full_2pct_margin"] - 1323.90) < 0.01
        assert abs(preview["notional_usd"] - 3228.90) < 0.01
        assert abs(preview["required_margin"] - 1076.30) < 1e-9
        assert abs(preview["size"] - 0.032289) < 1e-6
        assert preview["risk_pct_effective"] < LIVE_RISK_PCT
        # A preview never places.
        assert ex.created == []
        assert sess.last_gate is None


def test_place_writes_a_gate_packet_stamped_with_current_rev():
    with tempfile.TemporaryDirectory() as td:
        _seed_stale_session(td)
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
        assert sess.last_gate["gate_rev"] == LIVE_GATE_REV
        assert sess.last_gate["status"] == "sized_to_avail_margin"
        # Round-trip through the store: the packet survives as current.
        sess.persist_session()
        again = _session(td, ex, live=True)
        assert again.last_gate is not None
        assert again.last_gate["status"] == "sized_to_avail_margin"
        assert again.dropped_stale_gate is None


def test_balance_uses_ccxt_only_and_clears_a_cleared_assets_error():
    with tempfile.TemporaryDirectory() as td:
        _seed_stale_session(td)
        ex = FakeExchange()
        ex.balance = {"USDT": {"free": 1076.30, "used": 0.0, "total": 1076.30}}
        sess = _session(td, ex, live=True)
        assert "account/assets" in sess.last_error
        sess._refresh_account()
        assert sess.live_equity == 1076.30
        assert sess.available_margin == 1076.30
        assert sess.last_error == ""
        assert sess.balance_error == ""
        assert sess.balance_ok_at is not None
        snap = sess.snapshot_extra()
        assert snap["balance_source"] == "ccxt.mexc.fetch_balance({'type': 'swap'})"
        assert snap["client"] == "ccxt.mexc"


def test_no_native_hmac_or_hand_signed_assets_call_in_src():
    """The assets GET is ccxt's contract route, not a native client of ours."""
    src = Path(__file__).resolve().parents[1] / "src"
    offenders = []
    for path in src.rglob("*.py"):
        for lineno, raw in enumerate(path.read_text().splitlines(), start=1):
            line = raw.strip()
            if line.startswith("#"):
                continue
            for needle in (
                "api/v1/private/account/assets",
                "hmac.new",
                "Signature=",
                "ApiKey",
            ):
                if needle in line:
                    offenders.append(f"{path.name}:{lineno}:{needle}")
    assert offenders == []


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
