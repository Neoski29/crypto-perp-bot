"""Tests for max_drawdown / expectancy / win_rate helpers."""

from __future__ import annotations

import pytest

from crypto_perp_bot.metrics.report import expectancy, max_drawdown, win_rate


def test_max_drawdown_simple_peak_trough():
    # 100 → 120 → 90 → 110: peak 120, trough 90 → DD $30 / 25%
    curve = [100.0, 120.0, 90.0, 110.0]
    dd_abs, dd_pct, reason = max_drawdown(curve)
    assert reason == "ok"
    assert dd_abs == pytest.approx(30.0)
    assert dd_pct == pytest.approx(0.25)


def test_max_drawdown_monotonic_up_is_zero():
    curve = [100.0, 101.0, 105.0, 110.0]
    dd_abs, dd_pct, reason = max_drawdown(curve)
    assert reason == "ok"
    assert dd_abs == pytest.approx(0.0)
    assert dd_pct == pytest.approx(0.0)


def test_max_drawdown_too_short():
    dd_abs, dd_pct, reason = max_drawdown([100.0])
    assert dd_abs is None and dd_pct is None
    assert "≥2" in reason


def test_max_drawdown_prefers_worst_peak_trough():
    # First dip 10 from 100; later dip 40 from 200 → max is 40 / 20%
    curve = [100.0, 90.0, 200.0, 160.0]
    dd_abs, dd_pct, reason = max_drawdown(curve)
    assert reason == "ok"
    assert dd_abs == pytest.approx(40.0)
    assert dd_pct == pytest.approx(0.2)


def test_expectancy_mean_pnl():
    val, reason = expectancy([10.0, -4.0, 8.0, -2.0])
    assert reason == "ok"
    assert val == pytest.approx(3.0)


def test_expectancy_empty():
    val, reason = expectancy([])
    assert val is None
    assert "no closed" in reason


def test_win_rate():
    val, reason = win_rate([1.0, -1.0, 2.0, 0.0, 3.0])
    assert reason == "ok"
    # 0.0 is not a win (>0); 3 wins of 5
    assert val == pytest.approx(0.6)


def test_win_rate_empty():
    val, reason = win_rate([])
    assert val is None
    assert "no closed" in reason
