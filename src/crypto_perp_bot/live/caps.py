"""HARD CAPS for H8b live. Never downsize to a margin-cap / 1-contract toy size.

Trader lock (2026-08-23):
- Size the paper model only: 2% equity at the actual stop (≥0.4%), lev ≤3× isolated.
- If that required margin does not fit available USDT → skip, status=defer_until_topup.
- Do NOT place ~$76 entries sized as margin-cap (~1.2% equity). That is not the paper model.
- 1-contract smoke is OFF unless Pedro passes --allow-smoke-1-contract.
- Size off live fetch_balance. Do not assume a +$1000 top-up until the balance shows it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

# --- Locked live identity ---------------------------------------------------
LIVE_CLIENT = "ccxt.mexc"
LIVE_MARKET_TYPE = "swap"
LIVE_STRATEGY_ID = "h8b_fib_15m"
LIVE_SIGNAL = "signal_15m_maker"
LIVE_SYMBOL = "BTCUSDT"
LIVE_CCXT_SYMBOL = "BTC/USDT:USDT"

# --- Risk / venue caps ------------------------------------------------------
LIVE_RISK_PCT = 0.02
LIVE_MAX_LEVERAGE = 3.0
LIVE_MARGIN_MODE = "isolated"
LIVE_DAILY_KILL_PCT = 0.03
LIVE_MAX_ENTRIES_PER_UTC_DAY = 1
LIVE_MIN_STOP_PCT = 0.004  # 0.4%
LIVE_TP_R = 2.5
LIVE_BE_R = 1.0
LIVE_TIME_STOP_MINUTES = 90
LIVE_MAX_SPREAD_BPS = 3.0
LIVE_HYBRID_ADD = False
LIVE_WITHDRAW = False

# Fees for live sizing / BE (tip). Taker 8 bps fill-verified; maker 6 bps unverified.
LIVE_MAKER_FEE = 0.0006
LIVE_TAKER_FEE = 0.0008

# Elon/Trader: defer live create_order until fetch_balance equity is ~$1000
# (do not assume the top-up until the balance shows it). Watch/arm stays OK.
LIVE_MIN_EQUITY_TO_ENTER = 1000.0

# Computed flag at ~$76: full 2% @ 0.4% / 3× needs ~$127 margin (no-fee).
REF_BOOK_EQUITY = 76.0
LIVE_MIN_AVAILABLE_MARGIN_TO_ENTER = (
    REF_BOOK_EQUITY * LIVE_RISK_PCT / LIVE_MIN_STOP_PCT
) / LIVE_MAX_LEVERAGE  # ≈ 126.67 USDT
# MEXC min 1 contract is ~$7.7 notional — allowed by venue, forbidden by Trader.
MIN_1_CONTRACT_NOTIONAL_USD = 7.7


def computed_book_flag() -> dict[str, Any]:
    """Always-on PR/dashboard flag for the current ~$76 book. BLOCKED."""
    need = (REF_BOOK_EQUITY * LIVE_RISK_PCT / LIVE_MIN_STOP_PCT) / LIVE_MAX_LEVERAGE
    return {
        "can_enter": False,
        "reason": "defer_until_topup",
        "status": "BLOCKED",
        "equity": REF_BOOK_EQUITY,
        "avail": REF_BOOK_EQUITY,
        "margin_need": need,
        "margin_need_rounded": round(need, 0),
        "min_stop_pct": LIVE_MIN_STOP_PCT,
        "max_leverage": LIVE_MAX_LEVERAGE,
        "risk_pct": LIVE_RISK_PCT,
        "min_1ctr_notional": MIN_1_CONTRACT_NOTIONAL_USD,
        "smoke_1_contract": False,
        "margin_cap": False,
        "equity_floor": LIVE_MIN_EQUITY_TO_ENTER,
        "note": (
            f"At equity~${REF_BOOK_EQUITY:.0f}, full 2% @ stop≥0.4% lev≤3× "
            f"needs margin~${need:.0f} → BLOCKED. "
            f"Min 1ctr notional ~${MIN_1_CONTRACT_NOTIONAL_USD} OK on venue but "
            "Trader forbids smoke/margin-cap. "
            f"Entries gated until equity ≥ ${LIVE_MIN_EQUITY_TO_ENTER:.0f}."
        ),
    }


LIVE_CAPS: dict[str, Any] = {
    "client": LIVE_CLIENT,
    "market_type": LIVE_MARKET_TYPE,
    "strategy": LIVE_STRATEGY_ID,
    "signal": LIVE_SIGNAL,
    "symbol": LIVE_SYMBOL,
    "risk_pct": LIVE_RISK_PCT,
    "max_leverage": LIVE_MAX_LEVERAGE,
    "margin_mode": LIVE_MARGIN_MODE,
    "daily_kill_pct": LIVE_DAILY_KILL_PCT,
    "max_entries_per_utc_day": LIVE_MAX_ENTRIES_PER_UTC_DAY,
    "min_stop_pct": LIVE_MIN_STOP_PCT,
    "tp_r": LIVE_TP_R,
    "be_r": LIVE_BE_R,
    "time_stop_minutes": LIVE_TIME_STOP_MINUTES,
    "max_spread_bps": LIVE_MAX_SPREAD_BPS,
    "hybrid_add": LIVE_HYBRID_ADD,
    "withdraw": LIVE_WITHDRAW,
    "maker_fee": LIVE_MAKER_FEE,
    "taker_fee": LIVE_TAKER_FEE,
    "maker_fee_verified": False,
    "taker_fee_verified": True,
    "min_equity_to_enter": LIVE_MIN_EQUITY_TO_ENTER,
    "min_available_margin_to_enter": LIVE_MIN_AVAILABLE_MARGIN_TO_ENTER,
    "size_model": "full_2pct_only",
    "margin_cap_downsize": False,
    "smoke_1_contract": False,
    "assume_topup_usdt": None,
    "computed_book": computed_book_flag(),
}


def stop_frac(entry: float, stop: float) -> float:
    if entry <= 0:
        return float("inf")
    return abs(float(entry) - float(stop)) / float(entry)


def round_trip_fee_frac(
    maker_fee: float = LIVE_MAKER_FEE, taker_fee: float = LIVE_TAKER_FEE
) -> float:
    """Maker-in + taker-out (stop is force taker)."""
    return float(maker_fee) + float(taker_fee)


def required_notional_for_2pct(
    equity: float,
    entry: float,
    stop: float,
    *,
    risk_pct: float = LIVE_RISK_PCT,
    maker_fee: float = LIVE_MAKER_FEE,
    taker_fee: float = LIVE_TAKER_FEE,
) -> float:
    """Notional so stop + RT fees ≈ risk_pct of equity. Never shrinks to margin."""
    sf = stop_frac(entry, stop)
    denom = sf + round_trip_fee_frac(maker_fee, taker_fee)
    if denom <= 1e-12 or equity <= 0:
        return 0.0
    return (float(equity) * float(risk_pct)) / denom


def required_margin_for_2pct(
    equity: float,
    entry: float,
    stop: float,
    *,
    leverage: float = LIVE_MAX_LEVERAGE,
    risk_pct: float = LIVE_RISK_PCT,
    maker_fee: float = LIVE_MAKER_FEE,
    taker_fee: float = LIVE_TAKER_FEE,
) -> float:
    notional = required_notional_for_2pct(
        equity,
        entry,
        stop,
        risk_pct=risk_pct,
        maker_fee=maker_fee,
        taker_fee=taker_fee,
    )
    lev = min(float(leverage), LIVE_MAX_LEVERAGE)
    if lev <= 0:
        return float("inf")
    return notional / lev


def min_stop_margin_no_fee(equity: float) -> float:
    """Trader $127 figure: (E × 2%) / 0.4% / 3×. Fees omitted, matches the ~$76 call."""
    if equity <= 0:
        return float("inf")
    return (float(equity) * LIVE_RISK_PCT / LIVE_MIN_STOP_PCT) / LIVE_MAX_LEVERAGE


@dataclass
class EntryGateDecision:
    approved: bool
    status: str
    reason: str
    notional_usd: float = 0.0
    required_margin: float = 0.0
    available_margin: float = 0.0
    equity: float = 0.0
    leverage: float = LIVE_MAX_LEVERAGE
    stop_pct: float = 0.0
    risk_pct: float = LIVE_RISK_PCT
    smoke_1_contract: bool = False
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "approved": self.approved,
            "status": self.status,
            "reason": self.reason,
            "notional_usd": self.notional_usd,
            "required_margin": self.required_margin,
            "available_margin": self.available_margin,
            "equity": self.equity,
            "leverage": self.leverage,
            "stop_pct": self.stop_pct,
            "risk_pct": self.risk_pct,
            "smoke_1_contract": self.smoke_1_contract,
            "details": dict(self.details),
        }


def evaluate_live_entry(
    *,
    equity: Optional[float],
    available_margin: Optional[float],
    entry: float,
    stop: float,
    leverage: float = LIVE_MAX_LEVERAGE,
    allow_smoke_1_contract: bool = False,
    min_notional_usd: float = 0.0,
    min_contract_margin: float = 0.0,
    one_contract_notional: float = 0.0,
    one_contract_risk_pct: float = 0.0,
    entries_today: int = 0,
    halted: bool = False,
    maker_fee: float = LIVE_MAKER_FEE,
    taker_fee: float = LIVE_TAKER_FEE,
) -> EntryGateDecision:
    """Approve only a full 2% paper-model size. Else skip / defer_until_topup."""
    lev = min(float(leverage), LIVE_MAX_LEVERAGE)
    sf = stop_frac(entry, stop)
    base = {
        "client": LIVE_CLIENT,
        "signal": LIVE_SIGNAL,
        "equity_floor": LIVE_MIN_EQUITY_TO_ENTER,
        "min_available_floor": LIVE_MIN_AVAILABLE_MARGIN_TO_ENTER,
        "topup_assumed": False,
        "can_enter": False,
    }

    if halted:
        return EntryGateDecision(
            False,
            "halted",
            "kill switch / pause — no live create_order",
            leverage=lev,
            stop_pct=sf,
            details=base,
        )
    if entries_today >= LIVE_MAX_ENTRIES_PER_UTC_DAY:
        return EntryGateDecision(
            False,
            "max_1_per_utc_day",
            "max 1 live entry per UTC day",
            leverage=lev,
            stop_pct=sf,
            details=base,
        )
    if equity is None or available_margin is None:
        return EntryGateDecision(
            False,
            "watch_only_no_balance",
            "no live equity yet — arm/watch only, do not assume top-up",
            leverage=lev,
            stop_pct=sf,
            details=base,
        )
    eq = float(equity)
    avail = float(available_margin)
    if eq <= 0 or avail < 0:
        return EntryGateDecision(
            False,
            "watch_only_no_balance",
            "live equity not positive — size off fetch_balance only",
            equity=eq,
            available_margin=avail,
            leverage=lev,
            stop_pct=sf,
            details=base,
        )
    if entry <= 0 or stop <= 0:
        return EntryGateDecision(
            False, "invalid_prices", "invalid entry/stop", equity=eq, available_margin=avail
        )
    if sf < LIVE_MIN_STOP_PCT - 1e-12:
        return EntryGateDecision(
            False,
            "stop_too_tight",
            f"stop {sf:.4%} < min {LIVE_MIN_STOP_PCT:.2%}",
            equity=eq,
            available_margin=avail,
            leverage=lev,
            stop_pct=sf,
            details=base,
        )

    notional = required_notional_for_2pct(
        eq, entry, stop, maker_fee=maker_fee, taker_fee=taker_fee
    )
    req_m = required_margin_for_2pct(
        eq, entry, stop, leverage=lev, maker_fee=maker_fee, taker_fee=taker_fee
    )
    tight_margin = min_stop_margin_no_fee(eq)
    base = {
        **base,
        "margin_need": tight_margin,
        "avail": avail,
        "equity": eq,
    }

    # Elon/Trader: no live entries until equity clears ~$1000 (top-up on balance).
    if eq + 1e-9 < LIVE_MIN_EQUITY_TO_ENTER:
        return EntryGateDecision(
            False,
            "defer_until_topup",
            (
                f"equity {eq:.2f} < {LIVE_MIN_EQUITY_TO_ENTER:.0f} USDT floor "
                f"— defer live create_order until top-up shows ~$1000. "
                f"Watch/arm OK. margin_need≈{tight_margin:.0f} avail={avail:.2f} "
                f"(full 2% @ 0.4% / 3×)."
            ),
            notional_usd=notional,
            required_margin=req_m,
            available_margin=avail,
            equity=eq,
            leverage=lev,
            stop_pct=sf,
            details={**base, "min_stop_margin_no_fee": tight_margin},
        )

    # Small-account margin floor (~$127 on the $76 book) — keep as a backstop.
    if avail + 1e-9 < LIVE_MIN_AVAILABLE_MARGIN_TO_ENTER:
        return EntryGateDecision(
            False,
            "defer_until_topup",
            (
                f"available {avail:.2f} < {LIVE_MIN_AVAILABLE_MARGIN_TO_ENTER:.2f} "
                "USDT floor (full 2% @ 0.4% / 3× on the ~$76 book). "
                "Watch OK; do not margin-cap size."
            ),
            notional_usd=notional,
            required_margin=req_m,
            available_margin=avail,
            equity=eq,
            leverage=lev,
            stop_pct=sf,
            details={**base, "min_stop_margin_no_fee": tight_margin},
        )

    if req_m > avail + 1e-9:
        return EntryGateDecision(
            False,
            "defer_until_topup",
            (
                f"required_margin_for_2pct {req_m:.2f} > available {avail:.2f} "
                "— skip live create_order (no margin-cap / no 1.2% undersize)"
            ),
            notional_usd=notional,
            required_margin=req_m,
            available_margin=avail,
            equity=eq,
            leverage=lev,
            stop_pct=sf,
            details={**base, "min_stop_margin_no_fee": tight_margin},
        )

    if min_notional_usd > 0 and notional + 1e-9 < min_notional_usd:
        if allow_smoke_1_contract and one_contract_notional > 0:
            if one_contract_risk_pct - 1e-12 > LIVE_RISK_PCT:
                return EntryGateDecision(
                    False,
                    "skip_min_notional",
                    "1 contract would exceed 2% risk — skip (smoke flag does not force)",
                    notional_usd=notional,
                    required_margin=req_m,
                    available_margin=avail,
                    equity=eq,
                    leverage=lev,
                    stop_pct=sf,
                    details=base,
                )
            if min_contract_margin > avail + 1e-9:
                return EntryGateDecision(
                    False,
                    "defer_until_topup",
                    "exchange min contract margin > available — skip, do not force",
                    notional_usd=notional,
                    required_margin=req_m,
                    available_margin=avail,
                    equity=eq,
                    leverage=lev,
                    stop_pct=sf,
                    details=base,
                )
            return EntryGateDecision(
                True,
                "smoke_1_contract",
                "Pedro --allow-smoke-1-contract: one contract only",
                notional_usd=one_contract_notional,
                required_margin=min_contract_margin,
                available_margin=avail,
                equity=eq,
                leverage=lev,
                stop_pct=sf,
                smoke_1_contract=True,
                details=base,
            )
        return EntryGateDecision(
            False,
            "skip_min_notional",
            "full 2% size below exchange min notional — skip (smoke 1-contract flag off)",
            notional_usd=notional,
            required_margin=req_m,
            available_margin=avail,
            equity=eq,
            leverage=lev,
            stop_pct=sf,
            details=base,
        )

    return EntryGateDecision(
        True,
        "approved",
        "full 2% paper-model size fits available margin at lev≤3×",
        notional_usd=notional,
        required_margin=req_m,
        available_margin=avail,
        equity=eq,
        leverage=lev,
        stop_pct=sf,
        details={**base, "can_enter": True, "margin_need": req_m, "avail": avail},
    )


def entry_readiness(
    *,
    equity: Optional[float],
    available_margin: Optional[float],
    entry: Optional[float] = None,
    stop: Optional[float] = None,
    halted: bool = False,
    entries_today: int = 0,
) -> dict[str, Any]:
    """Dashboard / PR flag. At ~$76: can_enter=false, margin_need≈127, avail≈76."""
    avail = None if available_margin is None else float(available_margin)
    eq = None if equity is None else float(equity)
    need_min = min_stop_margin_no_fee(eq) if eq and eq > 0 else None
    need = need_min
    if eq and entry and stop and float(entry) > 0:
        need = required_margin_for_2pct(eq, float(entry), float(stop))
    row: dict[str, Any] = {
        "can_enter": False,
        "reason": "defer_until_topup",
        "margin_need": need,
        "margin_need_at_min_stop": need_min,
        "avail": avail,
        "equity": eq,
        "equity_floor": LIVE_MIN_EQUITY_TO_ENTER,
        "min_stop_pct": LIVE_MIN_STOP_PCT,
        "max_leverage": LIVE_MAX_LEVERAGE,
        "risk_pct": LIVE_RISK_PCT,
        "smoke_1_contract": False,
        "topup_assumed": False,
    }
    if halted:
        row["reason"] = "halted"
        return row
    if entries_today >= LIVE_MAX_ENTRIES_PER_UTC_DAY:
        row["reason"] = "max_1_per_utc_day"
        return row
    if eq is None or avail is None:
        row["reason"] = "watch_only_no_balance"
        return row
    if eq + 1e-9 < LIVE_MIN_EQUITY_TO_ENTER:
        row["reason"] = "defer_until_topup"
        row["margin_need"] = need_min  # ~$127 at ~$76 (2% @ 0.4% / 3×)
        return row
    if need is not None and need > avail + 1e-9:
        row["reason"] = "defer_until_topup"
        return row
    if avail + 1e-9 < LIVE_MIN_AVAILABLE_MARGIN_TO_ENTER:
        row["reason"] = "defer_until_topup"
        return row
    row["can_enter"] = True
    row["reason"] = "approved"
    return row
