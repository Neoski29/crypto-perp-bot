"""Paper matching engine — simulates fills with fee model. Never touches live venue."""

from __future__ import annotations

from typing import Optional
from uuid import uuid4

from crypto_perp_bot.config.settings import MAKER_FEE, TAKER_FEE
from crypto_perp_bot.execution.fills import plan_limit_mid_fill
from crypto_perp_bot.models import (
    Candle,
    Fill,
    IntentAction,
    OrderBookSnapshot,
    Position,
    PositionLeg,
    Side,
    TradeIntent,
    utcnow,
)
from crypto_perp_bot.risk_engine.engine import RiskEngine, fee_rate


class PaperMatcher:
    def __init__(
        self,
        risk: RiskEngine,
        maker_fee: float = MAKER_FEE,
        taker_fee: float = TAKER_FEE,
        exit_slip_bp: float = 0.0,
    ) -> None:
        self.risk = risk
        self.maker_fee = maker_fee
        self.taker_fee = taker_fee
        # Optional extra slip on taker/stop exits (H8b paper: 1 bp).
        self.exit_slip_bp = float(exit_slip_bp)
        self.fills: list[Fill] = []
        self.positions: dict[str, Position] = {}
        self.fills.clear()

    def _fill_price(
        self,
        intent: TradeIntent,
        book: OrderBookSnapshot,
        *,
        candle: Optional[Candle] = None,
        bar: Optional[Candle] = None,
        prev_close: Optional[float] = None,
    ) -> tuple[float, bool]:
        """Returns (price, is_maker_fill). Accepts candle= or bar=."""
        c = candle if candle is not None else bar
        limit = getattr(intent, "limit_price", None)
        meta = getattr(intent, "meta", None) or {}
        if meta.get("fill_on_signal") and limit:
            return float(limit), True
        plan = plan_limit_mid_fill(
            intent.side,
            book,
            c,
            want_maker=bool(intent.is_maker),
            prev_close=prev_close,
            limit_price=limit,
            require_touch=bool(limit),
        )
        if not plan.filled:
            return 0.0, False
        return plan.price, plan.is_maker

    def try_open(
        self,
        intent: TradeIntent,
        equity: float,
        book: OrderBookSnapshot,
        halted: bool = False,
        *,
        candle: Optional[Candle] = None,
        bar: Optional[Candle] = None,
        prev_close: Optional[float] = None,
    ) -> tuple[bool, str, Optional[Position], Optional[Fill]]:
        decision = self.risk.validate_open(intent, equity, book=book, halted=halted)
        if not decision.approved:
            return False, decision.reason, None, None

        lev = decision.adjusted_leverage or intent.leverage
        px, maker_fill = self._fill_price(
            intent, book, candle=candle, bar=bar, prev_close=prev_close
        )
        if px <= 0:
            return False, "limit_not_touched", None, None
        qty = intent.size_usd / px if px > 0 else 0.0
        fee = intent.size_usd * fee_rate(maker_fill, self.maker_fee, self.taker_fee)
        fill = Fill(
            symbol=intent.symbol,
            side=intent.side,
            price=px,
            size=qty,
            fee=fee,
            is_maker=maker_fill,
            order_id=str(uuid4()),
        )
        pos = Position(
            symbol=intent.symbol,
            side=intent.side,
            leverage=lev,
            legs=[
                PositionLeg(
                    entry_price=px,
                    size=qty,
                    stop_price=intent.stop_price,
                )
            ],
            trail_stop=intent.stop_price,
        )
        self.fills.append(fill)
        self.positions[intent.symbol] = pos
        return True, "opened", pos, fill

    def try_add(
        self,
        intent: TradeIntent,
        equity_at_decision: float,
        book: OrderBookSnapshot,
        *,
        funding_adverse: bool = False,
        profit_banked: bool = False,
        tighter_trail: Optional[float] = None,
        candle: Optional[Candle] = None,
        bar: Optional[Candle] = None,
        prev_close: Optional[float] = None,
    ) -> tuple[bool, str, Optional[Position], Optional[Fill]]:
        pos = self.positions.get(intent.symbol)
        if pos is None:
            return False, "no position", None, None
        tighter_set = tighter_trail is not None
        decision = self.risk.validate_add(
            intent,
            pos,
            equity_at_decision,
            book=book,
            funding_adverse=funding_adverse,
            profit_banked=profit_banked or pos.profit_locked,
            tighter_trail_set=tighter_set,
        )
        if not decision.approved:
            return False, decision.reason, pos, None

        if tighter_trail is not None:
            stop_dec = self.risk.validate_stop_update(pos, tighter_trail)
            if not stop_dec.approved:
                return False, stop_dec.reason, pos, None
            pos.trail_stop = tighter_trail

        px, maker_fill = self._fill_price(
            intent, book, candle=candle, bar=bar, prev_close=prev_close
        )
        qty = intent.size_usd / px if px > 0 else 0.0
        fee = intent.size_usd * fee_rate(maker_fill, self.maker_fee, self.taker_fee)
        fill = Fill(
            symbol=intent.symbol,
            side=intent.side,
            price=px,
            size=qty,
            fee=fee,
            is_maker=maker_fill,
            order_id=str(uuid4()),
        )
        pos.legs.append(
            PositionLeg(entry_price=px, size=qty, stop_price=intent.stop_price)
        )
        pos.add_count += 1
        if profit_banked:
            pos.profit_locked = True
        self.fills.append(fill)
        return True, "added", pos, fill


    def restore_position(self, position: Position) -> None:
        """Reload a persisted open position (restart honesty)."""
        self.positions[position.symbol] = position

    def clear_positions(self) -> None:
        self.positions.clear()

    def lock_profit(self, symbol: str, new_stop: float) -> tuple[bool, str]:
        pos = self.positions.get(symbol)
        if pos is None:
            return False, "no position"
        dec = self.risk.validate_stop_update(pos, new_stop)
        if not dec.approved:
            return False, dec.reason
        pos.trail_stop = new_stop
        for leg in pos.legs:
            leg.stop_price = new_stop
        pos.profit_locked = True
        return True, "profit locked"

    def update_trail(
        self, symbol: str, atr: float, mult: float, last_price: float
    ) -> tuple[bool, str]:
        pos = self.positions.get(symbol)
        if pos is None:
            return False, "no position"
        dist = atr * mult
        if pos.side == Side.LONG:
            candidate = last_price - dist
        else:
            candidate = last_price + dist
        dec = self.risk.validate_stop_update(pos, candidate)
        if not dec.approved:
            return False, dec.reason
        pos.trail_stop = candidate
        return True, "trail updated"

    def flatten_all(self, books: dict[str, OrderBookSnapshot]) -> list[Fill]:
        closed: list[Fill] = []
        for sym in list(self.positions.keys()):
            fill = self.close_position(sym, books.get(sym))
            if fill:
                closed.append(fill)
        return closed

    def close_position(
        self, symbol: str, book: Optional[OrderBookSnapshot]
    ) -> Optional[Fill]:
        pos = self.positions.pop(symbol, None)
        if pos is None:
            return None
        if book is None:
            px = pos.avg_entry
        else:
            slip = self.exit_slip_bp if self.exit_slip_bp > 0 else 0.0
            if pos.side == Side.LONG:
                px = book.bid * (1.0 - slip)
            else:
                px = book.ask * (1.0 + slip)
        notional = px * pos.total_size
        fee = notional * self.taker_fee
        fill = Fill(
            symbol=symbol,
            side=pos.side,
            price=px,
            size=pos.total_size,
            fee=fee,
            is_maker=False,
            order_id=str(uuid4()),
            ts=utcnow(),
        )
        self.fills.append(fill)
        return fill
