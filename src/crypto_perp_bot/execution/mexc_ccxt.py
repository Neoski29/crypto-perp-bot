"""Live MEXC client = ccxt.mexc only. H8b / bot writes stay LIVE LOCKED until Pedro $ cap."""

from __future__ import annotations

from typing import Any, Optional

from crypto_perp_bot.execution.mexc_stub import MexcClientInterface

# ccxt mexc.create_order / create_swap_order → contractPrivatePostOrderCreate
# POST https://api.mexc.com/api/v1/private/order/create
CCXT_HTTP = "POST https://api.mexc.com/api/v1/private/order/create"
CCXT_METHOD = "contractPrivatePostOrderCreate"
DEFAULT_UNIFIED = "BTC/USDT:USDT"
# MEXC swap `vol` is contracts. ccxt sets vol=float(amount_to_precision(amount)).
# 1 contract on BTC_USDT = 0.0001 BTC — pass amount=1, never 1 BTC.
CONTRACT_AMOUNT = 1
LIVE_LOCK_MSG = (
    "LIVE LOCKED — venue client is ccxt.mexc, but place/cancel stay off "
    "until Pedro $ cap + human sign-off. No always-on H8b."
)


def to_unified_swap(symbol: str) -> str:
    raw = (symbol or "").strip()
    if not raw:
        return DEFAULT_UNIFIED
    if ":" in raw:
        return raw
    compact = raw.replace("_", "").replace("/", "").upper()
    if compact.endswith("USDT"):
        base = compact[:-4]
        return f"{base}/USDT:USDT"
    return raw


class MexcCcxtClient(MexcClientInterface):
    """Thin wrap of ccxt.mexc for place / cancel / positions. Writes locked by default."""

    def __init__(
        self,
        api_key: str = "",
        secret: str = "",
        *,
        live_locked: bool = True,
        exchange: Any = None,
        default_type: str = "swap",
    ) -> None:
        self.api_key = api_key
        self.secret = secret
        self.live_locked = live_locked
        self.execution_mode = "ccxt"
        self.default_type = default_type
        self._exchange = exchange

    def _ex(self) -> Any:
        if self._exchange is not None:
            return self._exchange
        try:
            import ccxt  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "ccxt is required for the live MEXC client: pip install 'ccxt>=4.5'"
            ) from exc
        self._exchange = ccxt.mexc(
            {
                "apiKey": self.api_key,
                "secret": self.secret,
                "enableRateLimit": True,
                "options": {"defaultType": self.default_type, "broker": "CCXT"},
            }
        )
        return self._exchange

    def _require_writes(self) -> None:
        if self.live_locked:
            raise RuntimeError(LIVE_LOCK_MSG)

    def get_ticker(self, symbol: str) -> dict[str, Any]:
        return dict(self._ex().fetch_ticker(to_unified_swap(symbol)) or {})

    def get_orderbook(self, symbol: str, limit: int = 20) -> dict[str, Any]:
        return dict(self._ex().fetch_order_book(to_unified_swap(symbol), limit) or {})

    def get_positions(self, symbol: Optional[str] = None) -> list[dict[str, Any]]:
        unified = to_unified_swap(symbol) if symbol else None
        symbols = [unified] if unified else None
        rows = self._ex().fetch_positions(symbols)
        return list(rows or [])

    def place_order(
        self,
        symbol: str = DEFAULT_UNIFIED,
        side: str = "buy",
        type: str = "limit",
        amount: float = CONTRACT_AMOUNT,
        price: Optional[float] = None,
        *,
        leverage: int = 5,
        open_type: int = 1,
        **kwargs: Any,
    ) -> dict[str, Any]:
        self._require_writes()
        params = {
            "leverage": int(leverage),
            "openType": int(open_type),
        }
        extra = kwargs.get("params")
        if isinstance(extra, dict):
            params.update(extra)
        created = self._ex().create_order(
            to_unified_swap(symbol),
            type,
            side,
            float(amount),
            price,
            params,
        )
        return dict(created or {})

    def cancel_order(self, symbol: str, order_id: str) -> dict[str, Any]:
        self._require_writes()
        return dict(self._ex().cancel_order(order_id, to_unified_swap(symbol)) or {})

    def revoke_api_key(self) -> dict[str, Any]:
        return {"ok": True, "noop": True, "mode": self.execution_mode, "via": "ccxt"}


def build_mexc_client(
    execution_mode: str = "paper",
    *,
    api_key: str = "",
    secret: str = "",
    allow_writes: bool = False,
) -> MexcClientInterface:
    """Bot stays on the stub. Live venue client is ccxt, never auto-wired for H8b."""
    from crypto_perp_bot.execution.mexc_stub import MexcClientStub

    if execution_mode == "live":
        return MexcCcxtClient(
            api_key,
            secret,
            live_locked=not allow_writes,
        )
    return MexcClientStub(execution_mode=execution_mode)
