"""HARD CAPS for H8b live. Prefer full 2%; undersize-to-fit when margin is short.

Pedro GO / Trader lock (2026-08-23, undersize-to-fit):
- Account gate: fetch_balance equity ≥ $1000 → can_enter=true.
- Per-signal: notional = risk$ / actual_stop_pct (+ RT fees); margin = notional/lev≤3.
  Prefer full 2% when that margin ≤ avail. If required_margin_for_2pct > avail,
  size down to max notional that fits avail at lev≤3× (isolated). Effective risk
  is then <2%. Status sized_to_avail_margin — do not skip forever.
- Still skip THAT signal if stop < 0.4% (stop_too_tight) or even min venue size
  (1 contract / min notional) cannot fit avail (skip_insufficient_margin).
  Never a global defer_until_topup after the equity floor.
- Never lev>3×. No smoke 1-contract exception unless Pedro passes the flag.
- Do NOT use (2% / min_stop_0.4%) / 3× = 1.667× equity as a capital floor.
- Size off live fetch_balance. computed_book uses that equity, never a hardcoded $76.

Every gate packet carries LIVE_GATE_REV so a packet persisted by an older build
cannot be replayed as if the running code had produced it.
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
LIVE_SIZE_MODEL = "full_2pct_prefer_undersize_to_fit"
LIVE_MARGIN_CAP_DOWNSIZE = True
# Bump when the sizing contract changes. Packets stamped with an older rev are
# dropped on restore instead of being shown as if this build had produced them.
LIVE_GATE_REV = "undersize_to_fit_v2"
LIVE_TP_R = 2.5
LIVE_BE_R = 1.0
LIVE_TIME_STOP_MINUTES = 90
LIVE_MAX_SPREAD_BPS = 3.0
LIVE_HYBRID_ADD = False
LIVE_WITHDRAW = False

# Fees for live sizing / BE (tip). Taker 8 bps fill-verified; maker 6 bps unverified.
LIVE_MAKER_FEE = 0.0006
LIVE_TAKER_FEE = 0.0008

# Elon/Trader: defer live create_order until fetch_balance equity is ~$1000.
# Watch/arm stays OK below the floor. After the floor, do not re-block on 0.4%.
LIVE_MIN_EQUITY_TO_ENTER = 1000.0

# Historical ~$76 book: (76 × 2%) / 0.4% / 3× ≈ $126.67. NOT a live gate.
REF_BOOK_EQUITY = 76.0
LIVE_MIN_AVAILABLE_MARGIN_TO_ENTER = (
    REF_BOOK_EQUITY * LIVE_RISK_PCT / LIVE_MIN_STOP_PCT
) / LIVE_MAX_LEVERAGE  # ≈ 126.67 USDT — reference only
# MEXC min 1 contract is ~$7.7 notional — allowed by venue, forbidden by Trader.
MIN_1_CONTRACT_NOTIONAL_USD = 7.7


def computed_book_flag(
    equity: Optional[float] = None,
    available_margin: Optional[float] = None,
    *,
    entry: Optional[float] = None,
    stop: Optional[float] = None,
    halted: bool = False,
    entries_today: int = 0,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Live book flag from fetch_balance. Never hardcodes $76."""
    ready = entry_readiness(
        equity=equity,
        available_margin=available_margin,
        entry=entry,
        stop=stop,
        halted=halted,
        entries_today=entries_today,
        dry_run=dry_run,
    )
    eq = ready.get("equity")
    need = ready.get("margin_need")
    if ready.get("can_enter"):
        status = "OPEN"
    elif ready.get("reason") == "watch_only_no_balance":
        status = "WATCH"
    else:
        status = "BLOCKED"
    if eq is None:
        note = (
            "No live fetch_balance in this process — watch/arm only. "
            f"can_enter uses live equity ≥ ${LIVE_MIN_EQUITY_TO_ENTER:.0f}. "
            f"Min 1ctr ~${MIN_1_CONTRACT_NOTIONAL_USD} venue-ok; Pedro unlocked undersize-to-fit "
            "(full 2% preferred; no 1-contract smoke)."
        )
    elif ready.get("can_enter"):
        note = (
            f"LIVE fetch_balance equity=${float(eq):.2f} ≥ ${LIVE_MIN_EQUITY_TO_ENTER:.0f} "
            "→ can_enter=true. Prefer full 2%; if that margin > avail, size to avail at lev≤3× "
            f"({ready.get('size_model') or 'sized_to_avail_margin'}). Skip only if stop < 0.4% "
            "or min venue size cannot fit. Do not use min-stop@0.4% as a global defer."
        )
    else:
        note = (
            f"LIVE fetch_balance equity=${float(eq):.2f} — {ready.get('reason')}. "
            f"Equity floor ${LIVE_MIN_EQUITY_TO_ENTER:.0f}. "
            f"Min 1ctr ~${MIN_1_CONTRACT_NOTIONAL_USD} venue-ok; Pedro unlocked undersize-to-fit."
        )
    return {
        "can_enter": bool(ready.get("can_enter")),
        "reason": ready.get("reason"),
        "status": status,
        "equity": eq,
        "avail": ready.get("avail"),
        "margin_need": need,
        "margin_need_rounded": None if need is None else round(float(need), 0),
        "min_stop_pct": LIVE_MIN_STOP_PCT,
        "max_leverage": LIVE_MAX_LEVERAGE,
        "risk_pct": LIVE_RISK_PCT,
        "min_1ctr_notional": MIN_1_CONTRACT_NOTIONAL_USD,
        "smoke_1_contract": False,
        "margin_cap": False,
        "margin_cap_downsize": LIVE_MARGIN_CAP_DOWNSIZE,
        "size_model": ready.get("size_model") or LIVE_SIZE_MODEL,
        "gate_rev": LIVE_GATE_REV,
        "risk_pct_effective": ready.get("risk_pct_effective"),
        "equity_floor": LIVE_MIN_EQUITY_TO_ENTER,
        "account_unlocked": bool(ready.get("account_unlocked")),
        "pending_skip": ready.get("pending_skip"),
        "label": "live_fetch_balance",
        "note": note,
        "dry_run": dry_run,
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
    """Historical 0.4% worst-case: (E × 2%) / 0.4% / 3× = 1.667×E. NOT a live gate."""
    if equity <= 0:
        return float("inf")
    return (float(equity) * LIVE_RISK_PCT / LIVE_MIN_STOP_PCT) / LIVE_MAX_LEVERAGE


def stop_fee_denom(
    entry: float,
    stop: float,
    *,
    maker_fee: float = LIVE_MAKER_FEE,
    taker_fee: float = LIVE_TAKER_FEE,
) -> float:
    return stop_frac(entry, stop) + round_trip_fee_frac(maker_fee, taker_fee)


def max_notional_for_avail(
    available_margin: float, leverage: float = LIVE_MAX_LEVERAGE
) -> float:
    """Largest notional that fits available isolated margin at lev≤3×. Never >3×."""
    lev = min(float(leverage), LIVE_MAX_LEVERAGE)
    if lev <= 0 or available_margin <= 0:
        return 0.0
    return float(available_margin) * lev


def effective_risk_pct(
    notional: float,
    equity: float,
    entry: float,
    stop: float,
    *,
    maker_fee: float = LIVE_MAKER_FEE,
    taker_fee: float = LIVE_TAKER_FEE,
) -> float:
    """Stop + RT fees as a fraction of equity for this notional. <0.02 when undersized."""
    if equity <= 0:
        return float("inf")
    return float(notional) * stop_fee_denom(
        entry, stop, maker_fee=maker_fee, taker_fee=taker_fee
    ) / float(equity)


def venue_min_notional_usd(min_notional_usd: float = 0.0) -> float:
    """Exchange min notional; default 1-contract ~$7.7. Not a smoke size."""
    if min_notional_usd > 0:
        return float(min_notional_usd)
    return MIN_1_CONTRACT_NOTIONAL_USD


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
    risk_pct_effective: float = 0.0
    size_model: str = "full_2pct"
    full_2pct_notional: float = 0.0
    full_2pct_margin: float = 0.0
    contracts: float = 0.0
    smoke_1_contract: bool = False
    details: dict[str, Any] = field(default_factory=dict)
    gate_rev: str = LIVE_GATE_REV

    def to_dict(self) -> dict[str, Any]:
        return {
            "gate_rev": self.gate_rev,
            "caps_size_model": LIVE_SIZE_MODEL,
            "margin_cap_downsize": LIVE_MARGIN_CAP_DOWNSIZE,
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
            "risk_pct_effective": self.risk_pct_effective,
            "size_model": self.size_model,
            "full_2pct_notional": self.full_2pct_notional,
            "full_2pct_margin": self.full_2pct_margin,
            "size": self.contracts,
            "contracts": self.contracts,
            "smoke_1_contract": self.smoke_1_contract,
            "details": dict(self.details),
        }


def gate_packet_is_current(packet: Optional[dict[str, Any]]) -> bool:
    """True only for a packet this build's gate produced.

    A packet persisted before the undersize-to-fit lock has no gate_rev (or an
    older one), so restoring it would advertise a skip the running gate would
    never emit.
    """
    if not isinstance(packet, dict) or not packet:
        return False
    return str(packet.get("gate_rev") or "") == LIVE_GATE_REV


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
    """Prefer full 2%; undersize to avail at lev≤3× when that margin does not fit."""
    lev = min(float(leverage), LIVE_MAX_LEVERAGE)
    sf = stop_frac(entry, stop)
    base: dict[str, Any] = {
        "client": LIVE_CLIENT,
        "signal": LIVE_SIGNAL,
        "equity_floor": LIVE_MIN_EQUITY_TO_ENTER,
        "topup_assumed": False,
        "can_enter": False,
        "account_unlocked": False,
        "size_model": "full_2pct",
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
    unlocked = eq + 1e-9 >= LIVE_MIN_EQUITY_TO_ENTER
    base = {
        **base,
        "can_enter": unlocked,
        "account_unlocked": unlocked,
        "avail": avail,
        "equity": eq,
    }
    if entry <= 0 or stop <= 0:
        return EntryGateDecision(
            False, "invalid_prices", "invalid entry/stop", equity=eq, available_margin=avail
        )
    if sf < LIVE_MIN_STOP_PCT - 1e-12:
        return EntryGateDecision(
            False,
            "stop_too_tight",
            f"stop {sf:.4%} < min {LIVE_MIN_STOP_PCT:.2%} — skip this signal",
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
    full_risk = effective_risk_pct(
        notional, eq, entry, stop, maker_fee=maker_fee, taker_fee=taker_fee
    )
    base = {
        **base,
        "margin_need": req_m,
        "avail": avail,
        "equity": eq,
        "full_2pct_notional": notional,
        "full_2pct_margin": req_m,
    }

    # Global defer is the $1000 equity floor only. Never 0.4% worst-case × equity.
    if not unlocked:
        return EntryGateDecision(
            False,
            "defer_until_topup",
            (
                f"equity {eq:.2f} < {LIVE_MIN_EQUITY_TO_ENTER:.0f} USDT floor "
                f"— defer live create_order until top-up shows ~$1000. "
                f"Watch/arm OK. avail={avail:.2f}."
            ),
            notional_usd=notional,
            required_margin=req_m,
            available_margin=avail,
            equity=eq,
            leverage=lev,
            stop_pct=sf,
            risk_pct_effective=full_risk,
            full_2pct_notional=notional,
            full_2pct_margin=req_m,
            details=base,
        )

    if req_m > avail + 1e-9:
        fit_notional = max_notional_for_avail(avail, lev)
        fit_margin = avail
        venue_min = venue_min_notional_usd(min_notional_usd)
        min_m = float(min_contract_margin) if min_contract_margin > 0 else (
            venue_min / lev if lev > 0 else float("inf")
        )
        if fit_notional + 1e-9 < venue_min or min_m > avail + 1e-9:
            return EntryGateDecision(
                False,
                "skip_insufficient_margin",
                (
                    f"required_margin_for_2pct {req_m:.2f} > available {avail:.2f} "
                    f"and min venue size (~${venue_min:.2f} notional / "
                    f"${min_m:.2f} margin) cannot fit — skip this signal (not smoke)."
                ),
                notional_usd=fit_notional,
                required_margin=req_m,
                available_margin=avail,
                equity=eq,
                leverage=lev,
                stop_pct=sf,
                risk_pct_effective=0.0,
                size_model="skip_below_min_size",
                full_2pct_notional=notional,
                full_2pct_margin=req_m,
                details={**base, "size_model": "skip_below_min_size"},
            )
        fit_risk = effective_risk_pct(
            fit_notional, eq, entry, stop, maker_fee=maker_fee, taker_fee=taker_fee
        )
        if fit_risk - 1e-12 > LIVE_RISK_PCT:
            # Should be impossible at lev≤3× with fit_notional = avail*lev < full.
            return EntryGateDecision(
                False,
                "skip_insufficient_margin",
                "undersize-to-fit would exceed 2% risk — skip (never lever >3×)",
                notional_usd=fit_notional,
                required_margin=req_m,
                available_margin=avail,
                equity=eq,
                leverage=lev,
                stop_pct=sf,
                risk_pct_effective=fit_risk,
                size_model="skip_risk_cap",
                full_2pct_notional=notional,
                full_2pct_margin=req_m,
                details=base,
            )
        return EntryGateDecision(
            True,
            "sized_to_avail_margin",
            (
                f"required_margin_for_2pct {req_m:.2f} > available {avail:.2f} "
                f"— sized to avail at {lev:.0f}× "
                f"(notional {fit_notional:.2f}, risk_pct_effective {fit_risk:.4%}). "
                "Account stays unlocked; never lev>3×."
            ),
            notional_usd=fit_notional,
            required_margin=fit_margin,
            available_margin=avail,
            equity=eq,
            leverage=lev,
            stop_pct=sf,
            risk_pct_effective=fit_risk,
            size_model="sized_to_avail_margin",
            full_2pct_notional=notional,
            full_2pct_margin=req_m,
            details={
                **base,
                "can_enter": True,
                "size_model": "sized_to_avail_margin",
                "risk_pct_effective": fit_risk,
            },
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
                    risk_pct_effective=full_risk,
                    full_2pct_notional=notional,
                    full_2pct_margin=req_m,
                    details=base,
                )
            if min_contract_margin > avail + 1e-9:
                return EntryGateDecision(
                    False,
                    "skip_insufficient_margin",
                    "exchange min contract margin > available — skip this signal, do not force",
                    notional_usd=notional,
                    required_margin=req_m,
                    available_margin=avail,
                    equity=eq,
                    leverage=lev,
                    stop_pct=sf,
                    risk_pct_effective=full_risk,
                    full_2pct_notional=notional,
                    full_2pct_margin=req_m,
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
                risk_pct_effective=float(one_contract_risk_pct),
                size_model="smoke_1_contract",
                full_2pct_notional=notional,
                full_2pct_margin=req_m,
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
            risk_pct_effective=full_risk,
            full_2pct_notional=notional,
            full_2pct_margin=req_m,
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
        risk_pct_effective=full_risk,
        size_model="full_2pct",
        full_2pct_notional=notional,
        full_2pct_margin=req_m,
        details={**base, "size_model": "full_2pct", "risk_pct_effective": full_risk},
    )


def gate_probe_at_min_stop(
    *,
    equity: Optional[float],
    available_margin: Optional[float],
    leverage: float = LIVE_MAX_LEVERAGE,
    entries_today: int = 0,
    halted: bool = False,
) -> EntryGateDecision:
    """Run the live gate on the worst allowed stop (0.4%) with no pending setup.

    Sizing depends only on stop_pct, so the synthetic price cancels out. This is
    what makes the running sizing model observable while entries_today=0 and no
    signal has fired — the state that let a stale skip packet stand unchallenged.
    """
    entry = 1.0
    stop = entry * (1.0 - LIVE_MIN_STOP_PCT)
    decision = evaluate_live_entry(
        equity=equity,
        available_margin=available_margin,
        entry=entry,
        stop=stop,
        leverage=leverage,
        min_notional_usd=MIN_1_CONTRACT_NOTIONAL_USD,
        entries_today=entries_today,
        halted=halted,
    )
    decision.contracts = 0.0
    decision.details = {
        **decision.details,
        "probe": True,
        "probe_stop_pct": LIVE_MIN_STOP_PCT,
        "pending_setup": False,
    }
    return decision


def entry_readiness(
    *,
    equity: Optional[float],
    available_margin: Optional[float],
    entry: Optional[float] = None,
    stop: Optional[float] = None,
    halted: bool = False,
    entries_today: int = 0,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Account-level live flag. Per-signal margin/stop never flips this after the floor.

    can_enter=true when fetch_balance equity ≥ $1000 (deposit cleared ~$1076.30),
    unless halted or max 1/UTC day. Reason is armed_awaiting_signal.
    A pending setup that cannot even fit min venue size is
    pending_skip=skip_insufficient_margin; a setup that fits only after
    undersize is pending_skip=sized_to_avail_margin (will enter at <2% risk).
    stop < 0.4% stays stop_too_tight. Never defer_until_topup after the floor.
    """
    avail = None if available_margin is None else float(available_margin)
    eq = None if equity is None else float(equity)
    setup_need = None
    setup_stop = None
    setup_risk = None
    setup_model = None
    if eq and entry and stop and float(entry) > 0 and float(stop) > 0:
        setup_stop = stop_frac(float(entry), float(stop))
        setup_need = required_margin_for_2pct(eq, float(entry), float(stop))
        setup_risk = LIVE_RISK_PCT
        setup_model = "full_2pct"
        if avail is not None and setup_need is not None and setup_need > avail + 1e-9:
            fit_n = max_notional_for_avail(avail)
            if fit_n + 1e-9 < MIN_1_CONTRACT_NOTIONAL_USD:
                setup_model = "skip_below_min_size"
                setup_risk = 0.0
            else:
                setup_model = "sized_to_avail_margin"
                setup_risk = effective_risk_pct(fit_n, eq, float(entry), float(stop))
        elif setup_need is not None:
            setup_risk = effective_risk_pct(
                required_notional_for_2pct(eq, float(entry), float(stop)),
                eq,
                float(entry),
                float(stop),
            )
    row: dict[str, Any] = {
        "can_enter": False,
        "reason": "watch_only_no_balance",
        "margin_need": setup_need,
        "avail": avail,
        "equity": eq,
        "equity_floor": LIVE_MIN_EQUITY_TO_ENTER,
        "account_unlocked": False,
        "pending_skip": None,
        "min_stop_pct": LIVE_MIN_STOP_PCT,
        "max_leverage": LIVE_MAX_LEVERAGE,
        "risk_pct": LIVE_RISK_PCT,
        "risk_pct_effective": setup_risk,
        # Never null: with no pending setup this is the account-level model.
        "size_model": setup_model or LIVE_SIZE_MODEL,
        "setup_size_model": setup_model,
        "margin_cap_downsize": LIVE_MARGIN_CAP_DOWNSIZE,
        "gate_rev": LIVE_GATE_REV,
        "smoke_1_contract": False,
        "topup_assumed": False,
        "dry_run": dry_run,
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
        return row
    row["account_unlocked"] = True
    row["can_enter"] = True
    row["reason"] = "armed_awaiting_signal"
    if setup_stop is not None and setup_stop < LIVE_MIN_STOP_PCT - 1e-12:
        row["pending_skip"] = "stop_too_tight"
        row["size_model"] = "stop_too_tight"
    elif setup_model == "skip_below_min_size":
        row["pending_skip"] = "skip_insufficient_margin"
    elif setup_model == "sized_to_avail_margin":
        row["pending_skip"] = "sized_to_avail_margin"
    return row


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
    "min_available_margin_to_enter": None,  # removed: 0.4% worst-case is not a capital floor
    "size_model": LIVE_SIZE_MODEL,
    "margin_cap_downsize": LIVE_MARGIN_CAP_DOWNSIZE,
    "gate_rev": LIVE_GATE_REV,
    "smoke_1_contract": False,
    "assume_topup_usdt": None,
    "computed_book": computed_book_flag(),
}
