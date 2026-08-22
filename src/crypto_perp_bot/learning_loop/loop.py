"""
Learning loop: review every 30 closes OR 3 days (whichever first);
change ONE variable at a time; no LLM every bar.
Reject updates that weaken risk. Persist state.
Default path tunes VwapFundingStrategy (vwap_funding_ab) knobs only.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Optional

from crypto_perp_bot.config.settings import LEARN_EVERY_CLOSES, LEARN_EVERY_DAYS, MAX_RISK_PCT
from crypto_perp_bot.models import utcnow
from crypto_perp_bot.persistence.store import Store

# Variables that may be tuned on VwapFundingStrategy (never risk ceilings).
# Old placeholder knobs (momentum_bps / stop_bps / atr_trail_mult / expected_edge_bps)
# are intentionally absent from the default bot path.
TUNABLE = (
    "vwap_buffer_bps",
    "vol_mult",
    "funding_skip",
    "funding_fade_enter",
    "atr_stop_mult",
    "trail_m1",
    "trail_m15",
    "trail_m25",
)

# Hard floors/ceilings — learning may NOT loosen risk
RISK_IMMUTABLE = {
    "max_risk_pct": MAX_RISK_PCT,
    "hard_cap_leverage_floor_when_liq_unsafe": 5.0,
}

@dataclass
class LearningState:
    vwap_buffer_bps: float = 5.0
    vol_mult: float = 1.2
    funding_skip: float = 0.0005
    funding_fade_enter: float = 0.0008
    atr_stop_mult: float = 1.0
    trail_m1: float = 1.0
    trail_m15: float = 0.75
    trail_m25: float = 0.5
    last_review_at: Optional[datetime] = None
    last_review_close_count: int = 0
    pending_variable: Optional[str] = None
    history: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {k: float(getattr(self, k)) for k in TUNABLE}
        d["last_review_at"] = self.last_review_at.isoformat() if self.last_review_at else None
        d["last_review_close_count"] = self.last_review_close_count
        d["pending_variable"] = self.pending_variable
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "LearningState":
        ls = cls()
        for k in TUNABLE:
            if k in d:
                setattr(ls, k, float(d[k]))
        if d.get("last_review_at"):
            ls.last_review_at = datetime.fromisoformat(d["last_review_at"])
        ls.last_review_close_count = int(d.get("last_review_close_count", 0))
        ls.pending_variable = d.get("pending_variable")
        return ls


def weakens_risk(variable: str, old: float, new: float) -> bool:
    """
    Reject if update would weaken risk controls.
    Learning must NEVER touch risk-engine hard caps (1% equity / leverage).
    Also reject wider stops, looser trails, or more permissive funding_skip.
    """
    if variable in (
        "max_risk_pct",
        "hard_cap_leverage",
        "hard_cap_leverage_floor_when_liq_unsafe",
        "unlocked_leverage",
    ):
        return True  # never touch via learning
    if variable == "atr_stop_mult" and new > old:
        return True  # larger stop distance = more $ risk
    if variable == "funding_skip" and new > old:
        return True  # admits worse-funded entries
    if variable in ("trail_m1", "trail_m15", "trail_m25") and new > old:
        return True  # looser ATR trail = more giveback
    return False


class LearningLoop:
    def __init__(
        self,
        store: Store,
        every_closes: int = LEARN_EVERY_CLOSES,
        every_days: int = LEARN_EVERY_DAYS,
    ) -> None:
        self.store = store
        self.every_closes = every_closes
        self.every_days = every_days
        self.state = self._load()

    def _load(self) -> LearningState:
        raw = self.store.get_meta("learning_state")
        if not raw:
            return LearningState()
        import json

        return LearningState.from_dict(json.loads(raw))

    def save(self) -> None:
        import json

        self.store.set_meta("learning_state", json.dumps(self.state.to_dict()))

    def due(self, closed_trade_count: int, now: Optional[datetime] = None) -> bool:
        now = now or utcnow()
        closes_due = (
            closed_trade_count - self.state.last_review_close_count
        ) >= self.every_closes
        if self.state.last_review_at is None:
            time_due = closed_trade_count > 0
        else:
            time_due = (now - self.state.last_review_at) >= timedelta(days=self.every_days)
        return closes_due or time_due

    def apply_to_strategy(self, strategy: Any) -> list[str]:
        """
        Copy accepted tunables onto a live strategy instance (e.g. VwapFundingStrategy).
        Only sets attributes that exist on the strategy. Returns names applied.
        """
        applied: list[str] = []
        for k in TUNABLE:
            if hasattr(strategy, k):
                setattr(strategy, k, float(getattr(self.state, k)))
                applied.append(k)
        return applied

    def knobs_from_strategy(self, strategy: Any) -> None:
        """Seed learning state from strategy attributes (startup sync before first review)."""
        for k in TUNABLE:
            if hasattr(strategy, k):
                setattr(self.state, k, float(getattr(strategy, k)))

    def propose_one_change(
        self,
        variable: str,
        new_value: float,
        *,
        force_reject_risk_weaken: bool = True,
        strategy: Any = None,
    ) -> dict[str, Any]:
        """Change ONE variable; reject if weakens risk; optionally apply to strategy."""
        if variable not in TUNABLE:
            result = {
                "accepted": False,
                "reason": f"variable {variable} not tunable (or risk-immutable)",
            }
            self.store.log_learning(variable, "", str(new_value), False, result["reason"])
            return result

        old = float(getattr(self.state, variable))
        if force_reject_risk_weaken and weakens_risk(variable, old, new_value):
            reason = f"reject: update would weaken risk ({variable} {old} → {new_value})"
            self.store.log_learning(variable, str(old), str(new_value), False, reason)
            result = {"accepted": False, "reason": reason, "old": old, "new": new_value}
            self.save()
            return result

        setattr(self.state, variable, new_value)
        self.state.pending_variable = variable
        self.state.last_review_at = utcnow()
        self.state.last_review_close_count = self.store.closed_trade_count()
        reason = "accepted single-variable update"
        self.store.log_learning(variable, str(old), str(new_value), True, reason)
        self.save()
        if strategy is not None:
            self.apply_to_strategy(strategy)
        return {"accepted": True, "reason": reason, "old": old, "new": new_value}

    def review_if_due(
        self,
        closed_trade_count: int,
        suggested: Optional[tuple[str, float]] = None,
        *,
        strategy: Any = None,
    ) -> Optional[dict[str, Any]]:
        if not self.due(closed_trade_count):
            return None
        if suggested is None:
            # Default tiny tweak: slightly tighter ATR stop (does not weaken risk)
            suggested = (
                "atr_stop_mult",
                max(0.5, self.state.atr_stop_mult * 0.95),
            )
        return self.propose_one_change(suggested[0], suggested[1], strategy=strategy)

    def next_default_suggestion(self) -> tuple[str, float]:
        """Deterministic one-knob suggestion for reviews (risk-neutral / tightening)."""
        return ("atr_stop_mult", max(0.5, self.state.atr_stop_mult * 0.95))
