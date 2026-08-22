"""Paper-run report helpers: drawdown, expectancy, win rate, PF, fee drag, gates."""

from __future__ import annotations

import statistics
from typing import Any, Optional, Sequence


def max_drawdown(
    equity_curve: Sequence[float],
) -> tuple[Optional[float], Optional[float], str]:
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
        dd_pct = dd_abs / peak if peak > 0 else 0.0
        if dd_abs > max_dd_abs:
            max_dd_abs = dd_abs
            max_dd_pct = dd_pct
    return max_dd_abs, max_dd_pct, "ok"


def expectancy(pnls: Sequence[float]) -> tuple[Optional[float], str]:
    n = len(pnls)
    if n == 0:
        return None, "no closed trades"
    return float(statistics.fmean(pnls)), "ok"


def win_rate(pnls: Sequence[float]) -> tuple[Optional[float], str]:
    n = len(pnls)
    if n == 0:
        return None, "no closed trades"
    wins = sum(1 for p in pnls if float(p) > 0)
    return wins / n, "ok"


def profit_factor(pnls: Sequence[float]) -> tuple[Optional[float], str]:
    gains = sum(float(p) for p in pnls if float(p) > 0)
    losses = sum(-float(p) for p in pnls if float(p) < 0)
    if losses <= 1e-12:
        if gains <= 0:
            return None, "no wins and no losses"
        return None, "no losses (undefined PF)"
    return gains / losses, "ok"


def fee_drag_pct(
    total_fees: float,
    equity_start: float,
) -> tuple[Optional[float], str]:
    if equity_start <= 0:
        return None, "equity_start must be positive"
    return float(total_fees) / float(equity_start), "ok"


def expectancy_after_fee_stress(
    pnls: Sequence[float],
    fees: Sequence[float],
    *,
    stress_mult: float = 2.0,
) -> tuple[Optional[float], str]:
    if not pnls:
        return None, "no closed trades"
    if len(fees) != len(pnls):
        return None, "fees series length mismatch"
    stressed = [
        float(p) - (stress_mult - 1.0) * float(f) for p, f in zip(pnls, fees)
    ]
    return float(statistics.fmean(stressed)), "ok"


def evaluate_paper_gate(
    *,
    n_closes: int,
    sharpe: Optional[float],
    max_dd_pct: Optional[float],
    profit_factor_val: Optional[float],
    expectancy_2x: Optional[float],
    min_closes: int = 100,
    min_sharpe: float = 1.0,
    max_dd: float = 0.15,
    min_pf: float = 1.3,
) -> dict[str, Any]:
    checks = {
        "closes_ge_100": n_closes >= min_closes,
        "sharpe_ge_1": sharpe is not None and sharpe >= min_sharpe,
        "max_dd_le_15pct": max_dd_pct is not None and max_dd_pct <= max_dd,
        "profit_factor_ge_1_3": profit_factor_val is not None
        and profit_factor_val >= min_pf,
        "expectancy_2x_fee_stress_gt_0": expectancy_2x is not None
        and expectancy_2x > 0,
    }
    return {
        "passed": all(checks.values()),
        "unlocks_live": False,
        "checks": checks,
        "thresholds": {
            "min_closes": min_closes,
            "min_sharpe": min_sharpe,
            "max_dd_pct": max_dd,
            "min_profit_factor": min_pf,
            "expectancy_2x_fee_stress": ">0",
        },
        "note": "Paper gate only — does NOT unlock live trading",
    }
