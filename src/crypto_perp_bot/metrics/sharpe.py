"""Sharpe stub for paper status — display only, not a live gate."""

from __future__ import annotations

import math
import statistics
from typing import Optional, Sequence


# Conventional annualization scale for the stub (trading-day analogy).
# Crypto runs 24/7; this is intentionally a simple display metric.
DEFAULT_PERIODS_PER_YEAR = 252
MIN_TRADES_FOR_SHARPE = 5


def sharpe_stub(
    pnls: Sequence[float],
    *,
    initial_equity: float = 10_000.0,
    periods_per_year: float = DEFAULT_PERIODS_PER_YEAR,
    min_trades: int = MIN_TRADES_FOR_SHARPE,
) -> tuple[Optional[float], str]:
    """
    Annualized return/vol stub from a closed-trade PnL series (after fees).

    Each closed trade is one period return = pnl / equity_before_trade.
    Returns (sharpe, reason). sharpe is None when not computable.
    Does NOT claim paper-gate pass/fail — callers note the ≥1 target separately.
    """
    n = len(pnls)
    if n < min_trades:
        return None, f"need ≥{min_trades} closed trades, have {n}"
    if initial_equity <= 0:
        return None, "initial equity must be positive"

    eq = float(initial_equity)
    rets: list[float] = []
    for p in pnls:
        rets.append(float(p) / eq if eq else 0.0)
        eq += float(p)

    if len(rets) < 2:
        return None, "need ≥2 period returns for volatility"

    mean = statistics.fmean(rets)
    stdev = statistics.stdev(rets)
    if stdev < 1e-12 or math.isnan(stdev):
        return None, "zero (or undefined) volatility in PnL returns"

    ann = math.sqrt(periods_per_year)
    return (mean / stdev) * ann, "ok"
