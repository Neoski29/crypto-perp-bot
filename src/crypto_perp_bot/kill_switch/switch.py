"""Daily kill / circuit breaker. Flatten all + halt. Revoke-API-key stub for live later."""

from __future__ import annotations

from typing import Callable, Optional

from crypto_perp_bot.execution.mexc_stub import MexcClientInterface
from crypto_perp_bot.models import OrderBookSnapshot


class KillSwitch:
    def __init__(
        self,
        daily_loss_kill_pct: float = 0.03,
        client: Optional[MexcClientInterface] = None,
    ) -> None:
        self.daily_loss_kill_pct = daily_loss_kill_pct
        self.client = client
        self.halted: bool = False
        self.halt_reason: str = ""

    def check_daily_loss(self, equity: float, day_start_equity: float) -> bool:
        if day_start_equity <= 0:
            return False
        dd = (day_start_equity - equity) / day_start_equity
        if dd >= self.daily_loss_kill_pct:
            self.trigger(f"daily loss {dd:.2%} >= kill {self.daily_loss_kill_pct:.2%}")
            return True
        return False

    def trigger(self, reason: str) -> None:
        self.halted = True
        self.halt_reason = reason

    def reset(self, allow: bool = False) -> bool:
        """Manual reset only when explicitly allowed (paper ops)."""
        if not allow:
            return False
        self.halted = False
        self.halt_reason = ""
        return True

    def execute(
        self,
        flatten_fn: Callable[[dict[str, OrderBookSnapshot]], list],
        books: dict[str, OrderBookSnapshot],
        reason: str,
    ) -> dict:
        """Flatten all + halt trading. Stub revoke-API-key (no-op in paper)."""
        self.trigger(reason)
        fills = flatten_fn(books)
        revoke_result = {"noop": True}
        if self.client is not None:
            revoke_result = self.client.revoke_api_key()
        return {
            "halted": True,
            "reason": reason,
            "flattened_fills": len(fills),
            "revoke_api_key": revoke_result,
        }
