"""Simple placeholder strategy for paper smoke tests."""

from __future__ import annotations

from typing import Optional, Sequence

from crypto_perp_bot.models import (
    Candle,
    IntentAction,
    OrderBookSnapshot,
    Side,
    TradeIntent,
)
from crypto_perp_bot.strategy_adapter.base import StrategyAdapter


class PlaceholderMomentumStrategy(StrategyAdapter):
    """
    Tiny momentum placeholder: if last close > prior close by threshold,
    emit a long open intent with ATR-ish stop distance (fixed bps stop).
    Not a production strategy — smoke tests only.
    """

    name = "placeholder_momentum"

    def __init__(
        self,
        lookback: int = 3,
        momentum_bps: float = 5.0,
        stop_bps: float = 25.0,
        size_usd: float = 200.0,
        leverage: float = 3.0,
        expected_edge_bps: float = 40.0,
        setup: str = "A",
    ) -> None:
        self.lookback = lookback
        self.momentum_bps = momentum_bps
        self.stop_bps = stop_bps
        self.size_usd = size_usd
        self.leverage = leverage
        self.expected_edge_bps = expected_edge_bps
        self.setup = setup  # A/B label for Market setups

    def on_bar(
        self,
        symbol: str,
        candles: Sequence[Candle],
        book: OrderBookSnapshot,
        *,
        open_interest: Optional[float] = None,
        oi_change_pct: Optional[float] = None,
        oi_prev: Optional[float] = None,
        candles_15m=None,
        candles_1d=None,
        price_change_1h: Optional[float] = None,
        position=None,
        unlocked_leverage: float = 3.0,
        **kwargs,
    ) -> list[TradeIntent]:
        _ = (open_interest, oi_prev, candles_15m, candles_1d, price_change_1h, position, unlocked_leverage, kwargs)
        if len(candles) < self.lookback + 1:
            return []
        if not self.oi_gate(oi_change_pct, min_oi_change=0.0):
            return []

        recent = candles[-1].close
        prior = candles[-(self.lookback + 1)].close
        if prior <= 0:
            return []
        move_bps = (recent - prior) / prior * 10_000.0
        entry = book.mid
        intents: list[TradeIntent] = []

        if move_bps >= self.momentum_bps:
            stop = entry * (1 - self.stop_bps / 10_000.0)
            intents.append(
                TradeIntent(
                    symbol=symbol,
                    side=Side.LONG,
                    action=IntentAction.OPEN,
                    entry_price=entry,
                    stop_price=stop,
                    size_usd=self.size_usd,
                    leverage=self.leverage,
                    is_maker=False,
                    expected_edge_bps=self.expected_edge_bps,
                    meta={"setup": self.setup, "move_bps": move_bps},
                )
            )
        elif move_bps <= -self.momentum_bps:
            stop = entry * (1 + self.stop_bps / 10_000.0)
            intents.append(
                TradeIntent(
                    symbol=symbol,
                    side=Side.SHORT,
                    action=IntentAction.OPEN,
                    entry_price=entry,
                    stop_price=stop,
                    size_usd=self.size_usd,
                    leverage=self.leverage,
                    is_maker=False,
                    expected_edge_bps=self.expected_edge_bps,
                    meta={"setup": self.setup, "move_bps": move_bps},
                )
            )
        return intents
