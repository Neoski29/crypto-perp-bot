"""Shared domain models."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional
from uuid import uuid4


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Side(str, Enum):
    LONG = "long"
    SHORT = "short"


class OrderType(str, Enum):
    MARKET = "market"
    LIMIT = "limit"


class IntentAction(str, Enum):
    OPEN = "open"
    ADD = "add"
    CLOSE = "close"
    FLATTEN = "flatten"


@dataclass
class Candle:
    symbol: str
    ts: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass
class OrderBookSnapshot:
    symbol: str
    bid: float
    ask: float
    bid_depth_10bps_usd: float
    ask_depth_10bps_usd: float
    volume_24h_usd: float
    funding_rate: float = 0.0
    ts: datetime = field(default_factory=utcnow)

    @property
    def mid(self) -> float:
        return (self.bid + self.ask) / 2.0

    @property
    def spread_bps(self) -> float:
        if self.mid <= 0:
            return float("inf")
        return (self.ask - self.bid) / self.mid * 10_000.0

    @property
    def min_depth_10bps_usd(self) -> float:
        return min(self.bid_depth_10bps_usd, self.ask_depth_10bps_usd)


@dataclass
class TradeIntent:
    """Strategy adapter emits intents; engine validates — never trades blindly."""

    symbol: str
    side: Side
    action: IntentAction
    entry_price: float
    stop_price: float
    size_usd: float  # notional before leverage considerations
    leverage: float = 3.0
    take_profit: Optional[float] = None
    is_maker: bool = False
    limit_price: Optional[float] = None  # resting LIMIT; None → mid (legacy)
    expected_edge_bps: float = 0.0
    meta: dict[str, Any] = field(default_factory=dict)
    intent_id: str = field(default_factory=lambda: str(uuid4()))
    created_at: datetime = field(default_factory=utcnow)


@dataclass
class PositionLeg:
    entry_price: float
    size: float  # contracts / qty in coin units
    stop_price: float
    opened_at: datetime = field(default_factory=utcnow)


@dataclass
class Position:
    symbol: str
    side: Side
    leverage: float
    legs: list[PositionLeg] = field(default_factory=list)
    trail_stop: Optional[float] = None
    profit_locked: bool = False
    add_count: int = 0
    position_id: str = field(default_factory=lambda: str(uuid4()))
    opened_at: datetime = field(default_factory=utcnow)

    @property
    def total_size(self) -> float:
        return sum(leg.size for leg in self.legs)

    @property
    def avg_entry(self) -> float:
        if not self.legs or self.total_size == 0:
            return 0.0
        return sum(leg.entry_price * leg.size for leg in self.legs) / self.total_size

    @property
    def effective_stop(self) -> float:
        if self.trail_stop is not None:
            return self.trail_stop
        if not self.legs:
            return 0.0
        # Most conservative: for long use max stop? Actually tightest risk:
        # long: highest stop among legs is more conservative for remaining risk calc
        # For risk remaining we use each leg's stop; for position stop we use trail or first.
        if self.side == Side.LONG:
            return max(leg.stop_price for leg in self.legs)
        return min(leg.stop_price for leg in self.legs)


@dataclass
class Fill:
    symbol: str
    side: Side
    price: float
    size: float
    fee: float
    is_maker: bool
    order_id: str
    ts: datetime = field(default_factory=utcnow)


@dataclass
class ClosedTrade:
    symbol: str
    side: Side
    entry: float
    exit: float
    size: float
    pnl: float
    fees: float
    leverage: float
    closed_at: datetime = field(default_factory=utcnow)
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class RiskDecision:
    approved: bool
    reason: str
    adjusted_leverage: Optional[float] = None
    adjusted_size_usd: Optional[float] = None
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class BotState:
    equity: float
    day_start_equity: float
    halted: bool = False
    halt_reason: str = ""
    leverage_unlocked: float = 3.0
    closed_trade_count: int = 0
    positions: list[Position] = field(default_factory=list)
    last_learn_at: Optional[datetime] = None
    last_learn_close_count: int = 0
