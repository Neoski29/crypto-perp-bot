"""Risk engine — hard gates. Never loosen for return chasing."""

from __future__ import annotations

from typing import Optional

from crypto_perp_bot.config.settings import (
    HARD_CAP_LEVERAGE,
    LEVERAGE_RUNGS,
    MAKER_FEE,
    MAX_ADD_SIZE_FRAC,
    MAX_ADDS,
    MAX_RISK_PCT,
    START_LEVERAGE_MAX,
    TAKER_FEE,
)
from crypto_perp_bot.models import (
    IntentAction,
    OrderBookSnapshot,
    Position,
    RiskDecision,
    Side,
    TradeIntent,
)


def fee_rate(is_maker: bool, maker: float = MAKER_FEE, taker: float = TAKER_FEE) -> float:
    return maker if is_maker else taker


def round_trip_fee_frac(
    is_maker: bool, maker: float = MAKER_FEE, taker: float = TAKER_FEE
) -> float:
    """Entry + exit fee fraction of notional."""
    r = fee_rate(is_maker, maker, taker)
    return 2.0 * r


def stop_distance_frac(entry: float, stop: float) -> float:
    if entry <= 0:
        return float("inf")
    return abs(entry - stop) / entry


def liquidation_distance_frac(
    leverage: float, side: Side, mmr: float = 0.004
) -> float:
    """
    Approximate isolated liquidation distance as fraction of entry.
    Isolated approx: liq ≈ 1/leverage - mmr (maintenance margin rate).
    """
    if leverage <= 0:
        return 0.0
    _ = side
    return max(0.0, (1.0 / leverage) - mmr)


def can_enforce_liq_gt_stop(
    leverage: float,
    entry: float,
    stop: float,
    is_maker: bool = False,
    maker: float = MAKER_FEE,
    taker: float = TAKER_FEE,
    mmr: float = 0.004,
) -> bool:
    """Require liquidation distance > stop distance after fees."""
    stop_d = stop_distance_frac(entry, stop)
    fee_pad = fee_rate(is_maker, maker, taker)
    effective_stop = stop_d + fee_pad
    liq_d = liquidation_distance_frac(leverage, Side.LONG, mmr=mmr)
    return liq_d > effective_stop


def capped_leverage(
    requested: float,
    entry: float,
    stop: float,
    is_maker: bool = False,
    hard_cap: float = HARD_CAP_LEVERAGE,
    maker: float = MAKER_FEE,
    taker: float = TAKER_FEE,
) -> float:
    """
    If we cannot enforce liq distance > stop (after fees), HARD CAP at hard_cap (default 5×).
    """
    lev = requested
    if not can_enforce_liq_gt_stop(
        lev, entry, stop, is_maker=is_maker, maker=maker, taker=taker
    ):
        lev = min(lev, hard_cap)
    while lev > 1.0 and not can_enforce_liq_gt_stop(
        lev, entry, stop, is_maker=is_maker, maker=maker, taker=taker
    ):
        lev = max(1.0, lev - 0.5)
    if not can_enforce_liq_gt_stop(
        requested, entry, stop, is_maker=is_maker, maker=maker, taker=taker
    ):
        lev = min(lev, hard_cap)
    return lev


def risk_pct_of_equity(
    equity: float,
    entry: float,
    stop: float,
    size_usd: float,
    is_maker: bool = False,
    maker: float = MAKER_FEE,
    taker: float = TAKER_FEE,
) -> float:
    """Dollar risk at stop (incl. fees on notional) / equity."""
    if equity <= 0 or entry <= 0:
        return float("inf")
    stop_d = stop_distance_frac(entry, stop)
    fee = round_trip_fee_frac(is_maker, maker, taker)
    dollar_risk = size_usd * (stop_d + fee)
    return dollar_risk / equity


def edge_survives_fees(
    expected_edge_bps: float,
    is_maker: bool = False,
    maker: float = MAKER_FEE,
    taker: float = TAKER_FEE,
    stress_mult: float = 1.0,
) -> bool:
    """Skip if fees eat edge. stress_mult=2 for 2× fee stress path."""
    rt_bps = round_trip_fee_frac(is_maker, maker, taker) * 10_000.0 * stress_mult
    return expected_edge_bps > rt_bps


class RiskEngine:
    """All hard gates for open / add / leverage."""

    def __init__(
        self,
        max_risk_pct: float = MAX_RISK_PCT,
        hard_cap_leverage: float = HARD_CAP_LEVERAGE,
        maker_fee: float = MAKER_FEE,
        taker_fee: float = TAKER_FEE,
        max_adds: int = MAX_ADDS,
        max_add_size_frac: float = MAX_ADD_SIZE_FRAC,
        max_spread_bps: float = 3.0,
    ) -> None:
        self.max_risk_pct = max_risk_pct
        self.hard_cap_leverage = hard_cap_leverage
        self.maker_fee = maker_fee
        self.taker_fee = taker_fee
        self.max_adds = max_adds
        self.max_add_size_frac = max_add_size_frac
        self.max_spread_bps = max_spread_bps
        self.unlocked_leverage: float = START_LEVERAGE_MAX  # start 2–3×

    def set_unlocked_leverage(self, lev: float) -> None:
        self.unlocked_leverage = lev

    def try_unlock_next_rung(self, proof_ok: bool) -> float:
        """Staged unlock only after proof at each rung: 3→5→8→15."""
        if not proof_ok:
            return self.unlocked_leverage
        for rung in LEVERAGE_RUNGS:
            if self.unlocked_leverage < rung:
                self.unlocked_leverage = rung
                break
        return self.unlocked_leverage

    def validate_open(
        self,
        intent: TradeIntent,
        equity: float,
        book: Optional[OrderBookSnapshot] = None,
        halted: bool = False,
    ) -> RiskDecision:
        if halted:
            return RiskDecision(False, "halted: kill switch active")
        if intent.action != IntentAction.OPEN:
            return RiskDecision(
                False, f"validate_open expects OPEN, got {intent.action}"
            )
        if equity <= 0:
            return RiskDecision(False, "equity must be positive")
        if intent.entry_price <= 0 or intent.stop_price <= 0:
            return RiskDecision(False, "invalid entry/stop")
        if intent.side == Side.LONG and intent.stop_price >= intent.entry_price:
            return RiskDecision(False, "long stop must be below entry")
        if intent.side == Side.SHORT and intent.stop_price <= intent.entry_price:
            return RiskDecision(False, "short stop must be above entry")

        if book is not None and book.spread_bps > self.max_spread_bps:
            return RiskDecision(
                False,
                f"spread blown: {book.spread_bps:.2f} bps > {self.max_spread_bps}",
            )

        if intent.expected_edge_bps > 0 and not edge_survives_fees(
            intent.expected_edge_bps,
            intent.is_maker,
            self.maker_fee,
            self.taker_fee,
        ):
            return RiskDecision(False, "fees eat edge")

        stress_ok = True
        if intent.expected_edge_bps > 0:
            stress_ok = edge_survives_fees(
                intent.expected_edge_bps,
                intent.is_maker,
                self.maker_fee,
                self.taker_fee,
                stress_mult=2.0,
            )

        req_lev = min(intent.leverage, self.unlocked_leverage)
        adj_lev = capped_leverage(
            req_lev,
            intent.entry_price,
            intent.stop_price,
            is_maker=intent.is_maker,
            hard_cap=self.hard_cap_leverage,
            maker=self.maker_fee,
            taker=self.taker_fee,
        )
        if not can_enforce_liq_gt_stop(
            adj_lev,
            intent.entry_price,
            intent.stop_price,
            is_maker=intent.is_maker,
            maker=self.maker_fee,
            taker=self.taker_fee,
        ):
            adj_lev = min(adj_lev, self.hard_cap_leverage)

        risk = risk_pct_of_equity(
            equity,
            intent.entry_price,
            intent.stop_price,
            intent.size_usd,
            is_maker=intent.is_maker,
            maker=self.maker_fee,
            taker=self.taker_fee,
        )
        if risk > self.max_risk_pct + 1e-12:
            return RiskDecision(
                False,
                f"risk {risk:.4%} exceeds max {self.max_risk_pct:.2%} of equity",
                adjusted_leverage=adj_lev,
                details={"risk_pct": risk, "fee_stress_2x_ok": stress_ok},
            )

        if not can_enforce_liq_gt_stop(
            adj_lev,
            intent.entry_price,
            intent.stop_price,
            is_maker=intent.is_maker,
            maker=self.maker_fee,
            taker=self.taker_fee,
        ):
            return RiskDecision(
                False,
                "liquidation distance not greater than stop distance after fees",
                adjusted_leverage=adj_lev,
            )

        return RiskDecision(
            True,
            "approved",
            adjusted_leverage=adj_lev,
            adjusted_size_usd=intent.size_usd,
            details={
                "risk_pct": risk,
                "fee_stress_2x_ok": stress_ok,
                "liq_dist": liquidation_distance_frac(adj_lev, intent.side),
                "stop_dist": stop_distance_frac(
                    intent.entry_price, intent.stop_price
                ),
            },
        )

    def validate_add(
        self,
        intent: TradeIntent,
        position: Position,
        equity_at_add_decision: float,
        book: Optional[OrderBookSnapshot] = None,
        funding_adverse: bool = False,
        profit_banked: bool = False,
        tighter_trail_set: bool = False,
    ) -> RiskDecision:
        """
        Hybrid add — ALL must pass:
        (a) bank/lock profit first
        (b) at most ONE add, size ≤50% of original
        (c) combined remaining risk if both stops hit ≤1% equity
        (d) tighter trail on whole position after add
        No add if funding adverse or spread blown.
        """
        if intent.action != IntentAction.ADD:
            return RiskDecision(
                False, f"validate_add expects ADD, got {intent.action}"
            )
        if position.add_count >= self.max_adds:
            return RiskDecision(False, "at most ONE add allowed")
        if not profit_banked and not position.profit_locked:
            return RiskDecision(False, "must bank/lock profit before add")
        if funding_adverse:
            return RiskDecision(False, "funding adverse — no add")
        if book is not None and book.spread_bps > self.max_spread_bps:
            return RiskDecision(False, f"spread blown: {book.spread_bps:.2f} bps")
        if not tighter_trail_set:
            return RiskDecision(
                False, "tighter trail required on whole position after add"
            )

        if not position.legs:
            return RiskDecision(False, "no original position to add to")

        original_notional = position.legs[0].entry_price * position.legs[0].size
        add_notional = intent.size_usd
        if original_notional <= 0:
            return RiskDecision(False, "invalid original notional")
        if add_notional > original_notional * self.max_add_size_frac + 1e-9:
            return RiskDecision(
                False,
                f"add size {add_notional} > {self.max_add_size_frac:.0%} "
                f"of original {original_notional}",
            )

        combined_risk_usd = 0.0
        for leg in position.legs:
            leg_notional = leg.entry_price * leg.size
            combined_risk_usd += leg_notional * (
                stop_distance_frac(leg.entry_price, leg.stop_price)
                + round_trip_fee_frac(intent.is_maker, self.maker_fee, self.taker_fee)
            )
        add_risk = intent.size_usd * (
            stop_distance_frac(intent.entry_price, intent.stop_price)
            + round_trip_fee_frac(intent.is_maker, self.maker_fee, self.taker_fee)
        )
        combined_risk_usd += add_risk
        if equity_at_add_decision <= 0:
            return RiskDecision(False, "invalid equity at add decision")
        combined_pct = combined_risk_usd / equity_at_add_decision
        if combined_pct > self.max_risk_pct + 1e-12:
            return RiskDecision(
                False,
                f"combined remaining risk {combined_pct:.4%} > "
                f"{self.max_risk_pct:.2%} equity",
                details={"combined_risk_pct": combined_pct},
            )

        return RiskDecision(
            True,
            "add approved",
            adjusted_size_usd=intent.size_usd,
            details={"combined_risk_pct": combined_pct},
        )

    def validate_stop_update(
        self,
        position: Position,
        new_stop: float,
    ) -> RiskDecision:
        """Never widen stops."""
        if not position.legs:
            return RiskDecision(False, "no position")
        cur = position.effective_stop
        if position.side == Side.LONG:
            if new_stop < cur - 1e-12:
                return RiskDecision(False, "never widen stops (long)")
        else:
            if new_stop > cur + 1e-12:
                return RiskDecision(False, "never widen stops (short)")
        return RiskDecision(True, "stop update ok")
