"""Strategy adapter interface — Market A/B setups + OI gate. No hardcoded permanent strategy in engine."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Optional, Sequence

from crypto_perp_bot.models import Candle, OrderBookSnapshot, Position, TradeIntent


class StrategyAdapter(ABC):
    """Emit trade intents only; risk/execution decide."""

    name: str = "base"

    @abstractmethod
    def on_bar(
        self,
        symbol: str,
        candles: Sequence[Candle],
        book: OrderBookSnapshot,
        *,
        open_interest: Optional[float] = None,
        oi_change_pct: Optional[float] = None,
        oi_prev: Optional[float] = None,
        candles_15m: Optional[Sequence[Candle]] = None,
        candles_1d: Optional[Sequence[Candle]] = None,
        price_change_1h: Optional[float] = None,
        position: Optional[Position] = None,
        unlocked_leverage: float = 3.0,
        **kwargs: Any,
    ) -> list[TradeIntent]:
        ...

    def oi_gate(
        self,
        oi_change_pct: Optional[float],
        min_oi_change: float = 0.0,
    ) -> bool:
        """Optional OI confirmation gate. Placeholder: pass if unknown."""
        if oi_change_pct is None:
            return True
        return abs(oi_change_pct) >= min_oi_change
