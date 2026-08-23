"""MEXC stub/interface. Live venue client is MexcCcxtClient; this stub never places."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Optional


class MexcClientInterface(ABC):
    """Interface for future live MEXC USDT-M. Paper mode must never call place_order for real."""

    @abstractmethod
    def get_ticker(self, symbol: str) -> dict[str, Any]:
        ...

    @abstractmethod
    def get_orderbook(self, symbol: str, limit: int = 20) -> dict[str, Any]:
        ...

    @abstractmethod
    def place_order(self, **kwargs: Any) -> dict[str, Any]:
        """Live placement — MUST raise in paper / stub."""
        ...

    @abstractmethod
    def cancel_order(self, symbol: str, order_id: str) -> dict[str, Any]:
        ...

    def get_positions(self, symbol: Optional[str] = None) -> list[dict[str, Any]]:
        """Open positions. Live path is MexcCcxtClient (ccxt.mexc), not native HMAC."""
        return []

    @abstractmethod
    def revoke_api_key(self) -> dict[str, Any]:
        """Stub for kill-switch live path: revoke trade key. No-op in paper."""
        ...


class MexcClientStub(MexcClientInterface):
    """Stub: returns fake data; place_order always refused."""

    def __init__(self, execution_mode: str = "paper") -> None:
        self.execution_mode = execution_mode

    def get_ticker(self, symbol: str) -> dict[str, Any]:
        return {"symbol": symbol, "lastPrice": "0", "stub": True}

    def get_orderbook(self, symbol: str, limit: int = 20) -> dict[str, Any]:
        return {"symbol": symbol, "bids": [], "asks": [], "stub": True, "limit": limit}

    def place_order(self, **kwargs: Any) -> dict[str, Any]:
        raise RuntimeError(
            "LIVE ORDER PLACEMENT DISABLED. "
            "Paper gate (Sharpe≥1 after fees, DD limit, 2× fee stress, kill switch) "
            "+ human sign-off required. EXECUTION_MODE must stay paper."
        )

    def cancel_order(self, symbol: str, order_id: str) -> dict[str, Any]:
        raise RuntimeError("LIVE cancel disabled in stub")

    def revoke_api_key(self) -> dict[str, Any]:
        # Interface present; no-op in paper
        return {"ok": True, "noop": True, "mode": self.execution_mode}
