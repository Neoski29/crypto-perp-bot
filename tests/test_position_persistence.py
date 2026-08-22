"""Open position + trail state survive process restarts (paper gate honesty)."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from crypto_perp_bot.bot import PerpBot
from crypto_perp_bot.config.settings import Settings
from crypto_perp_bot.models import Position, PositionLeg, Side
from crypto_perp_bot.persistence.store import Store


def _settings(td: str) -> Settings:
    return Settings(**{"DB_PATH": str(Path(td) / "paper.db"), "PAPER_EQUITY": 10_000.0})


def _run_until_open(bot: PerpBot, *, max_bars: int = 400, seed: int = 42) -> int:
    bot.feed.ensure_history_all(n=60)
    for i in range(max_bars):
        bot.process_bar(bar_index=i)
        if bot.matcher.positions:
            return i
    raise AssertionError(f"no open position within {max_bars} bars (seed={seed})")


def test_store_open_position_roundtrip():
    with tempfile.TemporaryDirectory() as td:
        store = Store(Path(td) / "t.db")
        row = {
            "symbol": "BTCUSDT",
            "side": "long",
            "leverage": 3.0,
            "trail_stop": 99.5,
            "profit_locked": True,
            "add_count": 1,
            "position_id": "abc",
            "opened_at": "2026-01-01T00:00:00+00:00",
            "legs": [
                {
                    "entry_price": 100.0,
                    "size": 0.1,
                    "stop_price": 99.0,
                    "opened_at": "2026-01-01T00:00:00+00:00",
                },
                {
                    "entry_price": 101.0,
                    "size": 0.05,
                    "stop_price": 99.5,
                    "opened_at": "2026-01-01T01:00:00+00:00",
                },
            ],
            "entry_fee": 0.12,
            "live": {
                "bars_open": 7,
                "max_hold": 48,
                "stop_distance": 1.0,
                "entry": 100.0,
                "side": "long",
                "setup": "A",
                "effective_stop": 99.5,
                "original_size_usd": 200.0,
                "trail": {"m1": 1.0, "m15": 0.75, "m25": 0.5},
            },
        }
        store.upsert_open_position(row)
        got = store.list_open_positions()
        assert len(got) == 1
        assert got[0]["symbol"] == "BTCUSDT"
        assert got[0]["trail_stop"] == pytest.approx(99.5)
        assert got[0]["profit_locked"] is True
        assert got[0]["add_count"] == 1
        assert len(got[0]["legs"]) == 2
        assert got[0]["entry_fee"] == pytest.approx(0.12)
        assert got[0]["live"]["bars_open"] == 7
        assert got[0]["live"]["effective_stop"] == pytest.approx(99.5)
        store.delete_open_position("BTCUSDT")
        assert store.list_open_positions() == []


def test_restart_reloads_open_position_and_trail():
    with tempfile.TemporaryDirectory() as td:
        settings = _settings(td)
        bot = PerpBot(settings=settings, seed=42)
        bar = _run_until_open(bot, seed=42)
        assert bot.matcher.positions
        sym = next(iter(bot.matcher.positions))
        pos = bot.matcher.positions[sym]
        live = bot.strategy._live[sym]
        saved_stop = float(pos.effective_stop)
        saved_trail = float(pos.trail_stop) if pos.trail_stop is not None else saved_stop
        saved_entry = float(pos.avg_entry)
        saved_size = float(pos.total_size)
        saved_side = pos.side
        saved_lev = float(pos.leverage)
        saved_bars = int(live.get("bars_open", 0))
        saved_eff = float(live["effective_stop"])
        saved_setup = live.get("setup")
        saved_stop_dist = float(live["stop_distance"])
        saved_fee = float(bot._open_entry_fees.get(sym, 0.0))
        equity = bot.equity

        # Simulate process exit: persist already done in process_bar
        bot.persist_runtime()
        del bot

        bot2 = PerpBot(settings=settings, seed=99)
        assert sym in bot2.matcher.positions
        pos2 = bot2.matcher.positions[sym]
        live2 = bot2.strategy._live[sym]
        assert pos2.side == saved_side
        assert pos2.avg_entry == pytest.approx(saved_entry)
        assert pos2.total_size == pytest.approx(saved_size)
        assert pos2.leverage == pytest.approx(saved_lev)
        assert float(pos2.effective_stop) == pytest.approx(saved_stop)
        assert float(pos2.trail_stop) == pytest.approx(saved_trail)
        assert float(live2["effective_stop"]) == pytest.approx(saved_eff)
        assert int(live2["bars_open"]) == saved_bars
        assert float(live2["stop_distance"]) == pytest.approx(saved_stop_dist)
        assert live2.get("setup") == saved_setup
        assert bot2._open_entry_fees.get(sym, 0.0) == pytest.approx(saved_fee)
        assert bot2.equity == pytest.approx(equity)
        # Risk engine must still reject a widen after reload
        if saved_side == Side.LONG:
            wider = saved_stop - abs(saved_stop) * 0.01 - 1.0
        else:
            wider = saved_stop + abs(saved_stop) * 0.01 + 1.0
        assert not bot2.risk.validate_stop_update(pos2, wider).approved
        _ = bar  # used for clarity / debugging


def test_restart_trail_never_widens_after_tighten():
    """Persisted trail must survive restart; subsequent updates still never widen."""
    with tempfile.TemporaryDirectory() as td:
        settings = _settings(td)
        bot = PerpBot(settings=settings, seed=7)
        # Inject a long with known trail
        pos = Position(
            symbol="BTCUSDT",
            side=Side.LONG,
            leverage=3.0,
            legs=[PositionLeg(entry_price=100.0, size=0.2, stop_price=98.0)],
            trail_stop=99.0,
            profit_locked=True,
            add_count=0,
        )
        bot.matcher.positions["BTCUSDT"] = pos
        bot._open_entry_fees["BTCUSDT"] = 0.05
        bot.strategy._live["BTCUSDT"] = {
            "bars_open": 12,
            "max_hold": 48,
            "stop_distance": 2.0,
            "entry": 100.0,
            "side": Side.LONG,
            "setup": "A",
            "effective_stop": 99.0,
            "original_size_usd": 200.0,
            "trail": {"m1": 1.0, "m15": 0.75, "m25": 0.5},
        }
        bot.persist_runtime()

        bot2 = PerpBot(settings=settings, seed=7)
        pos2 = bot2.matcher.positions["BTCUSDT"]
        assert float(pos2.trail_stop) == pytest.approx(99.0)
        assert float(bot2.strategy._live["BTCUSDT"]["effective_stop"]) == pytest.approx(
            99.0
        )
        # Tighten (allowed)
        ok = bot2.risk.validate_stop_update(pos2, 99.4)
        assert ok.approved
        pos2.trail_stop = 99.4
        bot2.strategy._live["BTCUSDT"]["effective_stop"] = 99.4
        bot2.persist_runtime()

        bot3 = PerpBot(settings=settings, seed=7)
        pos3 = bot3.matcher.positions["BTCUSDT"]
        assert float(pos3.effective_stop) == pytest.approx(99.4)
        assert float(bot3.strategy._live["BTCUSDT"]["effective_stop"]) == pytest.approx(
            99.4
        )
        # Widen back to 99.0 must be rejected
        assert not bot3.risk.validate_stop_update(pos3, 99.0).approved
        assert not bot3.risk.validate_stop_update(pos3, 98.5).approved


def test_paper_run_no_flatten_persists_open_across_restart():
    with tempfile.TemporaryDirectory() as td:
        settings = _settings(td)
        bot = PerpBot(settings=settings, seed=42)
        # Run enough bars to open; leave open
        summary = bot.run_paper(bars=120, seed=42, flatten_at_end=False)
        assert summary["flattened_at_end"] == 0
        # If still flat, force further bars until open (keep no-flatten honesty path)
        if not bot.matcher.positions:
            _run_until_open(bot, max_bars=400, seed=42)
        assert bot.matcher.positions
        before = {
            sym: (
                float(p.effective_stop),
                float(p.avg_entry),
                float(p.total_size),
                p.side.value,
                int(bot.strategy._live[sym]["bars_open"]),
                float(bot.strategy._live[sym]["effective_stop"]),
            )
            for sym, p in bot.matcher.positions.items()
        }
        bot.persist_runtime()

        bot2 = PerpBot(settings=settings, seed=1)
        assert set(bot2.matcher.positions.keys()) == set(before.keys())
        for sym, (stop, entry, size, side, bars, eff) in before.items():
            p = bot2.matcher.positions[sym]
            live = bot2.strategy._live[sym]
            assert p.side.value == side
            assert float(p.effective_stop) == pytest.approx(stop)
            assert float(p.avg_entry) == pytest.approx(entry)
            assert float(p.total_size) == pytest.approx(size)
            assert int(live["bars_open"]) == bars
            assert float(live["effective_stop"]) == pytest.approx(eff)

        # Continue bars after restart: trail must not widen vs restored stop
        restored_stops = {
            sym: float(p.effective_stop) for sym, p in bot2.matcher.positions.items()
        }
        bot2.feed.ensure_history_all(n=60)
        for i in range(30):
            if not bot2.matcher.positions:
                break
            bot2.process_bar(bar_index=1000 + i)
            for sym, p in bot2.matcher.positions.items():
                if sym not in restored_stops:
                    continue
                prev = restored_stops[sym]
                cur = float(p.effective_stop)
                if p.side == Side.LONG:
                    assert cur >= prev - 1e-9
                else:
                    assert cur <= prev + 1e-9
                restored_stops[sym] = cur


def test_flatten_clears_persisted_open_positions():
    with tempfile.TemporaryDirectory() as td:
        settings = _settings(td)
        bot = PerpBot(settings=settings, seed=42)
        _run_until_open(bot, seed=42)
        assert bot.store.list_open_positions()
        # Flatten via run_paper end
        bot.run_paper(bars=5, seed=42, flatten_at_end=True)
        assert bot.matcher.positions == {}
        assert bot.store.list_open_positions() == []
        bot2 = PerpBot(settings=settings, seed=42)
        assert bot2.matcher.positions == {}
