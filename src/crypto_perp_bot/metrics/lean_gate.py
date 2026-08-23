"""Lean paper PASS/FAIL — informational only, never unlocks live."""

from __future__ import annotations

from typing import Any, Optional, Sequence


LEAN_MIN_TRADES = 20
LEAN_MIN_PF = 1.25
LEAN_MAX_DD_PCT = 0.20
LEAN_MAX_TOP1 = 0.25


def top1_win_share(pnls: Sequence[float]) -> Optional[float]:
    """Largest win as a fraction of total wins. None if no wins."""
    wins = [float(p) for p in pnls if float(p) > 0]
    if not wins:
        return None
    total = sum(wins)
    if total <= 1e-12:
        return None
    return max(wins) / total


def is_death_miracle(
    pnls: Sequence[float],
    equity_curve: Sequence[float],
    *,
    start_equity: float,
) -> bool:
    """
    True when a net-green book is a resurrection:
    - removing the single best win goes red, or
    - equity printed ≤50% of start then recovered to net+.
    """
    if not pnls:
        return False
    net = sum(float(p) for p in pnls)
    if net <= 0:
        return False
    wins = [float(p) for p in pnls if float(p) > 0]
    if wins and net - max(wins) <= 1e-12:
        return True
    if equity_curve and start_equity > 0:
        floor = min(float(e) for e in equity_curve)
        if floor <= start_equity * 0.50:
            return True
    return False


def evaluate_lean_gate(
    *,
    equity_start: float,
    equity_end: float,
    pnls: Sequence[float],
    profit_factor: Optional[float],
    max_dd_pct: Optional[float],
    equity_curve: Sequence[float],
) -> dict[str, Any]:
    trades = len(pnls)
    net_plus = float(equity_end) > float(equity_start)
    top1 = top1_win_share(pnls)
    death = is_death_miracle(pnls, equity_curve, start_equity=float(equity_start))
    pf_ok = profit_factor is not None and float(profit_factor) >= LEAN_MIN_PF
    dd_ok = max_dd_pct is not None and float(max_dd_pct) <= LEAN_MAX_DD_PCT
    top1_ok = top1 is not None and float(top1) <= LEAN_MAX_TOP1
    checks = {
        "net_plus": net_plus,
        "pf_ge_1_25": pf_ok,
        "dd_le_20pct": dd_ok,
        "trades_ge_20": trades >= LEAN_MIN_TRADES,
        "top1_le_25pct": top1_ok,
        "not_death_miracle": not death,
    }
    return {
        "passed": all(checks.values()),
        "unlocks_live": False,
        "checks": checks,
        "top1_win_share": None if top1 is None else round(float(top1), 4),
        "death_miracle": death,
        "thresholds": {
            "min_trades": LEAN_MIN_TRADES,
            "min_profit_factor": LEAN_MIN_PF,
            "max_dd_pct": LEAN_MAX_DD_PCT,
            "max_top1_win_share": LEAN_MAX_TOP1,
            "net_plus": True,
            "death_miracle": False,
        },
        "note": "Lean PASS/FAIL does NOT unlock live trading.",
    }


__all__ = [
    "evaluate_lean_gate",
    "is_death_miracle",
    "top1_win_share",
    "LEAN_MIN_TRADES",
    "LEAN_MIN_PF",
    "LEAN_MAX_DD_PCT",
    "LEAN_MAX_TOP1",
]
