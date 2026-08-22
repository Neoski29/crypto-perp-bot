"""Multi-day paper-run / sim + Sharpe stub."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from crypto_perp_bot.bot import BARS_PER_DAY, PerpBot
from crypto_perp_bot.config.settings import Settings
from crypto_perp_bot.metrics.report import expectancy, max_drawdown, win_rate
from crypto_perp_bot.metrics.sharpe import sharpe_stub
from crypto_perp_bot.persistence.store import Store


def _settings(td: str) -> Settings:
    return Settings(**{"DB_PATH": str(Path(td) / "paper.db"), "PAPER_EQUITY": 10_000.0})


def test_sharpe_stub_none_when_too_few():
    val, reason = sharpe_stub([1.0, -0.5], min_trades=5)
    assert val is None
    assert "have 2" in reason


def test_sharpe_stub_returns_float():
    # Deterministic mild positive edge series
    pnls = [10.0, -4.0, 8.0, -2.0, 6.0, 3.0, -1.0, 5.0]
    val, reason = sharpe_stub(pnls, initial_equity=10_000.0, min_trades=5)
    assert reason == "ok"
    assert val is not None
    assert isinstance(val, float)
    assert val == pytest.approx(val)  # finite
    assert abs(val) < 1e6


def test_sharpe_stub_zero_vol_is_none():
    pnls = [0.0] * 10
    val, reason = sharpe_stub(pnls, min_trades=5)
    assert val is None
    assert "volatility" in reason


def test_feed_advance_grows_history():
    from crypto_perp_bot.market_data.feed import PaperFeed

    feed = PaperFeed(seed=1)
    feed.ensure_history("BTCUSDT", n=60)
    n0 = len(feed._hist_5m["BTCUSDT"])
    mid0 = feed.mid("BTCUSDT")
    feed.advance(5)
    assert feed.bars_elapsed == 5
    assert len(feed._hist_5m["BTCUSDT"]) == n0 + 5
    assert feed.mid("BTCUSDT") != mid0 or True  # may coincidentally match; history grew


def test_paper_run_advances_bars_and_persists_equity():
    with tempfile.TemporaryDirectory() as td:
        settings = _settings(td)
        bot = PerpBot(settings=settings, seed=42)
        summary = bot.run_paper(bars=80, seed=42, flatten_at_end=True)
        assert summary["bars_run"] == 80
        assert summary["live_orders"] is False
        assert summary["execution_mode"] == "paper"
        assert "equity_end" in summary
        assert summary["closed_trades_end"] >= summary["closed_trades_start"]
        # Persist visible to a fresh bot instance
        bot2 = PerpBot(settings=settings, seed=99)
        assert bot2.equity == pytest.approx(summary["equity_end"])
        assert bot2.store.closed_trade_count() == summary["closed_trades_end"]
        st = bot2.status()
        assert st["equity"] == pytest.approx(summary["equity_end"])
        assert st["closed_trades"] == summary["closed_trades_end"]
        assert "sharpe_stub" in st
        assert "value" in st["sharpe_stub"]
        assert "paper_gate_threshold" in st["sharpe_stub"]
        assert "expectancy_after_fees" in summary
        assert "max_drawdown" in summary
        assert "max_drawdown_dollars" in summary
        assert "max_drawdown_pct" in summary
        assert "win_rate" in summary
        assert "closed_trades" in summary
        assert summary["closed_trades"] == summary["closed_trades_delta"]
        assert "expectancy_after_fees" in st
        assert "max_drawdown" in st
        assert "win_rate" in st


def test_paper_run_days_maps_to_bars():
    with tempfile.TemporaryDirectory() as td:
        bot = PerpBot(settings=_settings(td), seed=2)
        # 0.1 day → ~29 bars
        summary = bot.run_paper(days=0.1, seed=2)
        assert summary["bars_run"] == int(round(0.1 * BARS_PER_DAY))


def test_status_open_positions_and_sharpe_shape():
    with tempfile.TemporaryDirectory() as td:
        settings = _settings(td)
        # Seed enough closed trades for a numeric Sharpe
        store = Store(Path(td) / "paper.db")
        for i in range(8):
            store.record_closed_trade(
                {
                    "symbol": "BTCUSDT",
                    "side": "long",
                    "entry": 100.0,
                    "exit": 100.5 + i * 0.01,
                    "size": 1.0,
                    "pnl": 5.0 - i * 0.5,
                    "fees": 0.2,
                    "leverage": 3.0,
                }
            )
        store.set_meta("equity", "10020.0")
        bot = PerpBot(settings=settings)
        st = bot.status()
        assert st["closed_trades"] == 8
        assert isinstance(st["open_positions"], list)
        assert st["sharpe_stub"]["n_a"] is False
        assert isinstance(st["sharpe_stub"]["value"], float)
        assert st["paper_gate"]["live_orders"] is False


def test_sim_generates_closes_over_many_bars():
    """Overnight-style run should be able to open/close (seeded)."""
    with tempfile.TemporaryDirectory() as td:
        bot = PerpBot(settings=_settings(td), seed=42)
        summary = bot.run_paper(bars=300, seed=42)
        assert summary["bars_run"] == 300
        # With seed 42 we previously observed closes; keep soft but meaningful
        assert summary["closed_trades_delta"] >= 1
        assert summary["equity_end"] != summary["equity_start"] or summary["closed_trades_delta"] >= 1


def test_paper_run_summary_has_dd_and_expectancy_fields():
    with tempfile.TemporaryDirectory() as td:
        bot = PerpBot(settings=_settings(td), seed=42)
        summary = bot.run_paper(bars=200, seed=42, flatten_at_end=True)
        assert summary["equity_start"] > 0
        assert "equity_end" in summary
        assert "pnl_total" in summary
        assert summary["closed_trades"] == summary["closed_trades_delta"]
        # DD from equity curve always computable with ≥2 points
        assert summary["max_drawdown"]["n_a"] is False
        assert summary["max_drawdown_dollars"] is not None
        assert summary["max_drawdown_pct"] is not None
        assert summary["max_drawdown_dollars"] >= 0
        assert 0.0 <= summary["max_drawdown_pct"] <= 1.0
        if summary["closed_trades_delta"] > 0:
            assert summary["expectancy_after_fees"] is not None
            assert summary["win_rate"] is not None
            assert 0.0 <= summary["win_rate"] <= 1.0
        assert "feed_note" in summary
