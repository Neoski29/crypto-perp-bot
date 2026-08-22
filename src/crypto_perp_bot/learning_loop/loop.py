"""
Learning loop: review every 30 closes OR 3 days (whichever first);
change ONE variable at a time; no LLM every bar.
Reject updates that weaken risk. Persist state.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Optional

from crypto_perp_bot.config.settings import LEARN_EVERY_CLOSES, LEARN_EVERY_DAYS, MAX_RISK_PCT
from crypto_perp_bot.models import utcnow
from crypto_perp_bot.persistence.store import Store

# Variables that may be tuned (never risk ceilings)
TUNABLE = (
    "atr_trail_mult",
    "momentum_bps",
    "stop_bps",
    "expected_edge_bps",
)

# Hard floors/ceilings — learning may NOT loosen risk
RISK_IMMUTABLE = {
    "max_risk_pct": MAX_RISK_PCT,
    "hard_cap_leverage_floor_when_liq_unsafe": 5.0,
}


@dataclass
class LearningState:
    atr_trail_mult: float = 1.5
    momentum_bps: float = 5.0
    stop_bps: float = 25.0
    expected_edge_bps: float = 40.0
    last_review_at: Optional[datetime] = None
    last_review_close_count: int = 0
    pending_variable: Optional[str] = None
    history: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "atr_trail_mult": self.atr_trail_mult,
            "momentum_bps": self.momentum_bps,
            "stop_bps": self.stop_bps,
            "expected_edge_bps": self.expected_edge_bps,
            "last_review_at": self.last_review_at.isoformat() if self.last_review_at else None,
            "last_review_close_count": self.last_review_close_count,
            "pending_variable": self.pending_variable,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "LearningState":
        ls = cls()
        for k in ("atr_trail_mult", "momentum_bps", "stop_bps", "expected_edge_bps"):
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
    - Increasing max risk → reject (immutable anyway)
    - Widening stop_bps → more risk per trade → reject
    - Decreasing expected_edge_bps below fee floor is ok strategically but
      loosening risk knobs is not.
    """
    if variable in ("max_risk_pct", "hard_cap_leverage"):
        return True  # never touch via learning
    if variable == "stop_bps" and new > old:
        return True  # wider stop = more $ risk for same size
    if variable == "atr_trail_mult" and new > old * 1.5:
        # Large trail widen ≈ more risk — reject aggressive loosen
        return True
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

    def propose_one_change(
        self,
        variable: str,
        new_value: float,
        *,
        force_reject_risk_weaken: bool = True,
    ) -> dict[str, Any]:
        """Change ONE variable; reject if weakens risk."""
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
        return {"accepted": True, "reason": reason, "old": old, "new": new_value}

    def review_if_due(
        self,
        closed_trade_count: int,
        suggested: Optional[tuple[str, float]] = None,
    ) -> Optional[dict[str, Any]]:
        if not self.due(closed_trade_count):
            return None
        if suggested is None:
            # Default tiny tweak: slightly tighter trail (does not weaken risk)
            suggested = ("atr_trail_mult", max(1.0, self.state.atr_trail_mult * 0.95))
        return self.propose_one_change(suggested[0], suggested[1])
