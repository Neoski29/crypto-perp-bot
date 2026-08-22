"""Honest paper fill helpers: maker-at-mid vs gap-through taker + 1bp slippage."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from crypto_perp_bot.models import Candle, OrderBookSnapshot, Side

SLIPPAGE_BP = 0.0001  # 1 bp


@dataclass
class FillPlan:
    price: float
    is_maker: bool
    reason: str


def plan_limit_mid_fill(
    side: Side,
    book: OrderBookSnapshot,
    candle: Optional[Candle],
    *,
    want_maker: bool,
    prev_close: Optional[float] = None,
) -> FillPlan:
    """
    Maker on limit mid when is_maker=True.
    If bar gaps through the limit → taker at worse side + 1 bp slippage.
    """
    mid = book.mid
    if mid <= 0:
        return FillPlan(price=0.0, is_maker=False, reason="invalid_mid")

    if not want_maker:
        if side == Side.LONG:
            px = book.ask * (1.0 + SLIPPAGE_BP)
        else:
            px = book.bid * (1.0 - SLIPPAGE_BP)
        return FillPlan(price=px, is_maker=False, reason="taker_cross")

    limit = mid
    gapped = False
    if candle is not None and prev_close is not None and prev_close > 0:
        # Classic gap-through: prior close on one side of limit, open already past it
        if side == Side.LONG and prev_close >= limit and candle.open < limit:
            gapped = True
        elif side == Side.SHORT and prev_close <= limit and candle.open > limit:
            gapped = True

    if gapped and candle is not None:
        if side == Side.LONG:
            worse = max(book.ask, float(candle.open))
            px = worse * (1.0 + SLIPPAGE_BP)
        else:
            worse = min(book.bid, float(candle.open))
            px = worse * (1.0 - SLIPPAGE_BP)
        return FillPlan(price=px, is_maker=False, reason="gap_through_taker")

    if candle is None:
        return FillPlan(price=limit, is_maker=True, reason="maker_mid")

    touched = candle.low <= limit <= candle.high
    if touched:
        return FillPlan(price=limit, is_maker=True, reason="maker_mid")

    # Limit never traded — still fill as taker at worse side (harness decides at close)
    if side == Side.LONG:
        px = book.ask * (1.0 + SLIPPAGE_BP)
    else:
        px = book.bid * (1.0 - SLIPPAGE_BP)
    return FillPlan(price=px, is_maker=False, reason="limit_not_touched_taker")
