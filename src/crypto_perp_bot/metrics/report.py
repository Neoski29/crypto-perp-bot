"""Paper-run report helpers: drawdown, expectancy, win rate (after fees)."""

from __future__ import annotations

import statistics
from typing import Optional, Sequence


def max_drawdown(
    equity_curve: Sequence[float],
) -> tuple[Optional[float], Optional[float], str]:
    """
    Peak-to-trough max drawdown from an equity curve (chronological).

    Returns (dd_dollars, dd_pct, reason). Magnitudes are >= 0.
    dd_pct is relative to the peak equity at which the drawdown started
    (fraction, e.g. 0.05 = 5%). Both None when not computable.
    """
    if len(equity_curve) < 2:
        return None, None, f"need ≥2 equity points, have {len(equity_curve)}"

    peak = float(equity_curve[0])
    max_dd_abs = 0.0
    max_dd_pct = 0.0
    for eq in equity_curve:
        e = float(eq)
        if e > peak:
            peak = e
        dd_abs = peak - e
        if peak > 0:
            dd_pct = dd_abs / peak
        else:
            dd_pct = 0.0
        if dd_abs > max_dd_abs:
            max_dd_abs = dd_abs
            max_dd_pct = dd_pct

    return max_dd_abs, max_dd_pct, "ok"


def expectancy(pnls: Sequence[float]) -> tuple[Optional[float], str]:
    """Mean PnL per closed trade (after fees). None when no trades."""
    n = len(pnls)
    if n == 0:
        return None, "no closed trades"
    return float(statistics.fmean(pnls)), "ok"


def win_rate(pnls: Sequence[float]) -> tuple[Optional[float], str]:
    """Fraction of closed trades with pnl > 0. None when no trades."""
    n = len(pnls)
    if n == 0:
        return None, "no closed trades"
    wins = sum(1 for p in pnls if float(p) > 0)
    return wins / n, "ok"
