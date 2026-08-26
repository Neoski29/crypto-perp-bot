"""MEXC live broker — ccxt.mexc USDT-M swap ONLY.

No native HMAC client. No withdraw / internal transfer. certifi SSL for Mac.
Cloud agents have no keys: place_order stays dry-run / blocked.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

from crypto_perp_bot.execution.mexc_stub import MexcClientInterface
from crypto_perp_bot.live.caps import (
    LIVE_CCXT_SYMBOL,
    LIVE_CLIENT,
    LIVE_MARGIN_MODE,
    LIVE_MARKET_TYPE,
    LIVE_MAX_LEVERAGE,
    LIVE_SYMBOL,
)
from crypto_perp_bot.market_data.http import public_ssl_context


def apply_certifi_ssl() -> str:
    """Point process SSL env at certifi. Safe to call many times."""
    import certifi

    ca = certifi.where()
    os.environ["SSL_CERT_FILE"] = ca
    os.environ["REQUESTS_CA_BUNDLE"] = ca
    os.environ.setdefault("CURL_CA_BUNDLE", ca)
    public_ssl_context()  # warm the same bundle used by public 5m
    return ca


# ccxt.mexc maps BOTH setMarginMode() and setLeverage() onto the same
# POST position/change_leverage request, so each one needs the full payload:
# leverage, openType (1 isolated / 2 cross) and positionType (1 long / 2 short).
_MEXC_OPEN_TYPE = {"isolated": 1, "cross": 2}
_MEXC_SHORT_SIDES = ("sell", "short", "open_short", "openshort", "2", "3")


def _mexc_position_type(side: Optional[str]) -> int:
    return 2 if str(side or "").strip().lower() in _MEXC_SHORT_SIDES else 1


def _leverage_already_set(exc: BaseException) -> bool:
    text = str(exc).lower()
    return any(hint in text for hint in ("already", "no need", "not modified", "unchanged"))


def _ccxt_parse_bug(exc: BaseException) -> bool:
    """ccxt.mexc.setMarginMode() parses MEXC's `{success, code}` body as a list.

    The change_leverage POST has already been accepted at that point, so the
    margin mode is set on the venue; only ccxt's response parsing blew up.
    setLeverage() returns the raw body, so it stays the authoritative check.

    Kept deliberately narrow: a missing/misnamed argument raises
    ArgumentsRequired or TypeError and must still surface.
    """
    return isinstance(exc, (KeyError, IndexError))


class LiveOrderBlocked(RuntimeError):
    """Live create_order refused (dry-run, no keys, gate, or withdraw)."""


class WithdrawDisabled(RuntimeError):
    """Withdraw / transfer is never implemented on this broker."""


@dataclass
class LiveAccountSnapshot:
    equity: Optional[float]
    available_margin: Optional[float]
    free_usdt: Optional[float] = None
    used_usdt: Optional[float] = None
    unrealized: float = 0.0
    raw: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "equity": self.equity,
            "available_margin": self.available_margin,
            "free_usdt": self.free_usdt,
            "used_usdt": self.used_usdt,
            "unrealized": self.unrealized,
        }


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class MexcCcxtBroker(MexcClientInterface):
    """Thin ccxt.mexc wrapper: place / cancel / positions / balance / orders."""

    client_name = LIVE_CLIENT
    market_type = LIVE_MARKET_TYPE
    ccxt_symbol = LIVE_CCXT_SYMBOL
    venue_symbol = LIVE_SYMBOL
    # ccxt.mexc maps this to contractPrivateGetAccountAssets, i.e.
    # GET api.mexc.com/api/v1/private/account/assets. We never sign that
    # request ourselves — there is no native HMAC path to re-enable.
    balance_source = "ccxt.mexc.fetch_balance({'type': 'swap'})"

    def __init__(
        self,
        api_key: str = "",
        secret: str = "",
        *,
        dry_run: bool = True,
        allow_live_orders: bool = False,
        exchange: Any = None,
        default_leverage: float = LIVE_MAX_LEVERAGE,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.secret = (secret or "").strip()
        self.dry_run = bool(dry_run)
        self.allow_live_orders = bool(allow_live_orders)
        self.default_leverage = min(float(default_leverage), LIVE_MAX_LEVERAGE)
        self.execution_mode = "live" if (allow_live_orders and not dry_run) else "watch"
        self.certifi_ca = apply_certifi_ssl()
        self._exchange = exchange
        self.last_dry_run: list[dict[str, Any]] = []

    # --- ccxt.mexc only -----------------------------------------------------

    def _import_ccxt(self) -> Any:
        try:
            import ccxt  # type: ignore
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError(
                "ccxt is required for live MEXC (pip install 'ccxt>=4.0'). "
                "No native HMAC client is provided."
            ) from exc
        return ccxt

    def _build_exchange(self) -> Any:
        ccxt = self._import_ccxt()
        apply_certifi_ssl()
        return ccxt.mexc(
            {
                "apiKey": self.api_key,
                "secret": self.secret,
                "enableRateLimit": True,
                "timeout": 20_000,
                "options": {
                    "defaultType": "swap",
                    "defaultSubType": "linear",
                    "marginMode": LIVE_MARGIN_MODE,
                    "adjustForTimeDifference": True,
                },
            }
        )

    @property
    def exchange(self) -> Any:
        if self._exchange is None:
            self._exchange = self._build_exchange()
        return self._exchange

    def has_keys(self) -> bool:
        return bool(self.api_key and self.secret)

    def can_place_live(self) -> bool:
        return (
            self.allow_live_orders
            and not self.dry_run
            and self.has_keys()
        )

    def _blocked_place(self, **kwargs: Any) -> dict[str, Any]:
        reason = "dry_run"
        if not self.allow_live_orders:
            reason = "live_orders_flag_off"
        elif not self.has_keys():
            reason = "no_keys"
        elif self.dry_run:
            reason = "dry_run"
        receipt = {
            "ok": False,
            "placed": False,
            "dry_run": True,
            "reason": reason,
            "client": self.client_name,
            "symbol": kwargs.get("symbol") or self.venue_symbol,
            "kwargs": {k: v for k, v in kwargs.items() if k != "secret"},
            "ts": _utcnow().isoformat(),
        }
        self.last_dry_run.append(receipt)
        return receipt

    # --- MexcClientInterface (plus live extras) -----------------------------

    def get_ticker(self, symbol: str) -> dict[str, Any]:
        return self.exchange.fetch_ticker(self._ccxt_sym(symbol))

    def get_orderbook(self, symbol: str, limit: int = 20) -> dict[str, Any]:
        return self.exchange.fetch_order_book(self._ccxt_sym(symbol), limit=limit)

    def place_order(self, **kwargs: Any) -> dict[str, Any]:
        """Live create_order via ccxt.mexc only. Blocked in watch/dry-run."""
        if not self.can_place_live():
            return self._blocked_place(**kwargs)
        return self.create_order(**kwargs)

    def cancel_order(self, symbol: str, order_id: str) -> dict[str, Any]:
        if not self.can_place_live():
            return self._blocked_place(action="cancel", symbol=symbol, order_id=order_id)
        return self.exchange.cancel_order(order_id, self._ccxt_sym(symbol))

    def revoke_api_key(self) -> dict[str, Any]:
        """Cannot revoke via ccxt. Caller must rotate the trade-only key on MEXC."""
        return {
            "ok": False,
            "noop": True,
            "mode": self.execution_mode,
            "note": "Rotate the trade-only key on MEXC — broker cannot revoke.",
        }

    # --- Explicit live API --------------------------------------------------

    def create_order(
        self,
        *,
        symbol: str = LIVE_SYMBOL,
        side: str,
        order_type: str,
        amount: float,
        price: Optional[float] = None,
        params: Optional[dict[str, Any]] = None,
        leverage: float = LIVE_MAX_LEVERAGE,
        reduce_only: bool = False,
    ) -> dict[str, Any]:
        if not self.can_place_live():
            return self._blocked_place(
                action="create_order",
                symbol=symbol,
                side=side,
                order_type=order_type,
                amount=amount,
                price=price,
                reduce_only=reduce_only,
            )
        lev = min(float(leverage), LIVE_MAX_LEVERAGE)
        if float(leverage) > LIVE_MAX_LEVERAGE + 1e-12:
            raise LiveOrderBlocked(f"leverage {leverage} > hard cap {LIVE_MAX_LEVERAGE}×")
        # A reduce-only close never opens margin: MEXC rejects a leverage change
        # while the position is open, and `side` is the closing side there.
        if not reduce_only:
            self.ensure_isolated_leverage(symbol, lev, side=side)
        extra = dict(params or {})
        extra.setdefault("marginMode", LIVE_MARGIN_MODE)
        if reduce_only:
            extra["reduceOnly"] = True
        return self.exchange.create_order(
            self._ccxt_sym(symbol),
            order_type,
            side,
            float(amount),
            None if str(order_type).lower() == "market" else price,
            extra,
        )

    def fetch_balance(self) -> LiveAccountSnapshot:
        if not self.has_keys() and self._exchange is None:
            return LiveAccountSnapshot(equity=None, available_margin=None, raw={"no_keys": True})
        raw = self.exchange.fetch_balance({"type": "swap"})
        usdt = raw.get("USDT") or raw.get("usdt") or {}
        free = usdt.get("free")
        used = usdt.get("used")
        total = usdt.get("total")
        if total is None:
            info = raw.get("info") or {}
            total = info.get("equity") or info.get("availableBalance")
        equity = float(total) if total is not None else None
        avail = float(free) if free is not None else equity
        return LiveAccountSnapshot(
            equity=equity,
            available_margin=avail,
            free_usdt=None if free is None else float(free),
            used_usdt=None if used is None else float(used),
            raw=raw if isinstance(raw, dict) else {"raw": raw},
        )

    def fetch_positions(self, symbol: Optional[str] = None) -> list[dict[str, Any]]:
        if not self.has_keys() and self._exchange is None:
            return []
        sym = self._ccxt_sym(symbol or self.venue_symbol)
        try:
            rows = self.exchange.fetch_positions([sym])
        except Exception:
            rows = self.exchange.fetch_positions()
        return [r for r in (rows or []) if abs(float(r.get("contracts") or 0)) > 0]

    def fetch_open_orders(self, symbol: Optional[str] = None) -> list[dict[str, Any]]:
        if not self.has_keys() and self._exchange is None:
            return []
        return list(
            self.exchange.fetch_open_orders(self._ccxt_sym(symbol or self.venue_symbol)) or []
        )

    def fetch_orders(self, symbol: Optional[str] = None, limit: int = 20) -> list[dict[str, Any]]:
        if not self.has_keys() and self._exchange is None:
            return []
        try:
            return list(
                self.exchange.fetch_orders(
                    self._ccxt_sym(symbol or self.venue_symbol), limit=limit
                )
                or []
            )
        except Exception:
            return self.fetch_open_orders(symbol)

    def fetch_my_trades(self, symbol: Optional[str] = None, limit: int = 20) -> list[dict[str, Any]]:
        """Best-effort recent fills via ccxt.mexc. Empty when none or no keys."""
        if not self.has_keys() and self._exchange is None:
            return []
        try:
            return list(
                self.exchange.fetch_my_trades(
                    self._ccxt_sym(symbol or self.venue_symbol), limit=limit
                )
                or []
            )
        except Exception:
            return []

    def _venue_sym(self, symbol: Optional[str]) -> str:
        s = (symbol or self.venue_symbol or "").upper()
        if "BTC" in s and "USDT" in s:
            return LIVE_SYMBOL
        if "/" in s:
            return s.split("/")[0] + "USDT"
        return s.replace(":USDT", "").replace("/", "") or LIVE_SYMBOL

    @staticmethod
    def _row_side_raw(row: dict[str, Any]) -> Any:
        info = row.get("info") if isinstance(row.get("info"), dict) else {}
        if row.get("side") not in (None, ""):
            return row.get("side")
        return info.get("side") or info.get("positionType")

    def _ui_side(self, side: Any) -> str:
        """Position side for the phone UI: long (Buy) or short (Sell).

        MEXC contract order side: 1 open long, 2 close short, 3 open short, 4 close long.
        """
        s = str(side or "").strip().lower()
        if s in ("1", "4", "buy", "long", "open_long", "openlong", "close_long", "closelong"):
            return "long"
        if s in ("2", "3", "sell", "short", "open_short", "openshort", "close_short", "closeshort"):
            return "short"
        return "long"

    def _fill_action(self, side: Any) -> str:
        """Buy vs sell of the venue fill — used to pair entry with the opposite exit."""
        s = str(side or "").strip().lower()
        if s in ("1", "2", "buy"):
            return "buy"
        if s in ("3", "4", "sell"):
            return "sell"
        if s in ("long", "open_long", "openlong"):
            return "buy"
        if s in ("short", "open_short", "openshort"):
            return "sell"
        return s or "buy"

    def _ui_when(self, value: Any) -> str:
        if value is None or value == "":
            return ""
        if isinstance(value, datetime):
            dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
            return dt.isoformat()
        if isinstance(value, (int, float)):
            ms = float(value)
            if ms > 1e12:
                ms = ms / 1000.0
            return datetime.fromtimestamp(ms, tz=timezone.utc).isoformat()
        return str(value)

    def _trade_sort_key(self, row: dict[str, Any]) -> float:
        ts = row.get("timestamp")
        if isinstance(ts, (int, float)):
            return float(ts)
        when = row.get("datetime") or row.get("closed_at")
        if isinstance(when, (int, float)):
            return float(when)
        text = str(when or "").strip()
        if text:
            try:
                dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt.timestamp() * 1000.0
            except ValueError:
                return 0.0
        return 0.0

    def _fill_pnl(self, row: dict[str, Any]) -> float:
        info = row.get("info") if isinstance(row.get("info"), dict) else {}
        pnl = (
            row.get("pnl")
            or row.get("realizedPnl")
            or info.get("profit")
            or info.get("realisedPnl")
            or info.get("realizedPnl")
            or 0
        )
        try:
            return float(pnl or 0)
        except (TypeError, ValueError):
            return 0.0

    def _fill_price(self, row: dict[str, Any]) -> Optional[float]:
        info = row.get("info") if isinstance(row.get("info"), dict) else {}
        raw = row.get("price") or row.get("average") or info.get("price") or info.get("avgPrice")
        if raw in (None, ""):
            return None
        try:
            return float(raw)
        except (TypeError, ValueError):
            return None

    def _closed_fill_row(
        self,
        *,
        entry_row: dict[str, Any],
        exit_row: dict[str, Any],
    ) -> dict[str, Any]:
        entry_px = self._fill_price(entry_row)
        exit_px = self._fill_price(exit_row)
        opened = self._ui_when(
            entry_row.get("datetime") or entry_row.get("timestamp") or entry_row.get("opened_at")
        )
        closed = self._ui_when(
            exit_row.get("datetime")
            or exit_row.get("closed_at")
            or exit_row.get("timestamp")
        )
        size = exit_row.get("amount") or exit_row.get("filled") or entry_row.get("amount")
        tid = exit_row.get("id") or entry_row.get("id")
        return {
            "id": tid,
            "symbol": self._venue_sym(str(exit_row.get("symbol") or entry_row.get("symbol") or "")),
            "side": self._ui_side(self._row_side_raw(entry_row)),
            "entry": entry_px,
            "exit": exit_px,
            "pnl": self._fill_pnl(exit_row) or self._fill_pnl(entry_row),
            "opened_at": opened,
            "closed_at": closed,
            "price": exit_px if exit_px is not None else exit_row.get("price"),
            "amount": size,
            "size": None if size in (None, "") else float(size),
        }

    def _single_fill_row(self, row: dict[str, Any]) -> dict[str, Any]:
        info = row.get("info") if isinstance(row.get("info"), dict) else {}
        px = self._fill_price(row)
        entry = info.get("entryPrice") or info.get("entry_price") or info.get("avgEntryPrice")
        try:
            entry_px = float(entry) if entry not in (None, "") else px
        except (TypeError, ValueError):
            entry_px = px
        when = self._ui_when(row.get("datetime") or row.get("closed_at") or row.get("timestamp"))
        opened = self._ui_when(row.get("opened_at") or info.get("opened_at")) or when
        size = row.get("amount") or row.get("filled")
        return {
            "id": row.get("id"),
            "symbol": self._venue_sym(str(row.get("symbol") or "")),
            "side": self._ui_side(self._row_side_raw(row)),
            "entry": entry_px,
            "exit": px,
            "pnl": self._fill_pnl(row),
            "opened_at": opened,
            "closed_at": when,
            "price": px if px is not None else row.get("price"),
            "amount": size,
            "size": None if size in (None, "") else float(size),
        }

    def open_trades_for_ui(self, symbol: Optional[str] = None) -> list[dict[str, Any]]:
        """Normalize fetch_positions for the phone dashboard."""
        rows: list[dict[str, Any]] = []
        for pos in self.fetch_positions(symbol):
            qty = abs(float(pos.get("contracts") or 0))
            if qty <= 0:
                continue
            side = self._ui_side(self._row_side_raw(pos))
            upnl = pos.get("unrealizedPnl")
            if upnl is None:
                upnl = pos.get("unrealized_pnl") or 0
            entry = pos.get("entryPrice") or pos.get("entry_price") or 0
            mark = pos.get("markPrice") or pos.get("mark_price")
            info = pos.get("info") if isinstance(pos.get("info"), dict) else {}
            opened = self._ui_when(
                pos.get("datetime")
                or pos.get("timestamp")
                or info.get("createTime")
                or info.get("ctime")
                or info.get("opened_at")
            )
            rows.append(
                {
                    "id": pos.get("id") or pos.get("positionId") or info.get("positionId"),
                    "symbol": self._venue_sym(str(pos.get("symbol") or "")),
                    "side": side or "long",
                    "entry": None if not entry else float(entry),
                    "size": qty,
                    "upnl": float(upnl or 0),
                    "mark": None if mark in (None, "") else float(mark),
                    "leverage": pos.get("leverage"),
                    "opened_at": opened or None,
                }
            )
        return rows

    def recent_fills_for_ui(self, n: int = 20, symbol: Optional[str] = None) -> list[dict[str, Any]]:
        """Last N closed live trades. Pair entry+exit when MEXC returns both fills."""
        trades: list[dict[str, Any]] = []
        try:
            trades = self.fetch_my_trades(symbol=symbol, limit=max(int(n) * 2, 20))
        except Exception:
            trades = []
        if not trades:
            try:
                orders = self.fetch_orders(symbol=symbol, limit=max(int(n) * 2, 20))
                trades = [
                    o
                    for o in orders
                    if str(o.get("status") or "").lower() in ("closed", "filled")
                ]
            except Exception:
                trades = []
        ordered = sorted(trades, key=self._trade_sort_key)
        pending: dict[str, dict[str, Any]] = {}
        paired: list[dict[str, Any]] = []
        used: set[int] = set()
        for row in ordered:
            sym = self._venue_sym(str(row.get("symbol") or ""))
            action = self._fill_action(self._row_side_raw(row))
            prev = pending.get(sym)
            if prev is None:
                pending[sym] = row
                continue
            if self._fill_action(self._row_side_raw(prev)) != action:
                paired.append(self._closed_fill_row(entry_row=prev, exit_row=row))
                used.add(id(prev))
                used.add(id(row))
                pending.pop(sym, None)
            else:
                pending[sym] = row
        leftovers = [self._single_fill_row(row) for row in trades if id(row) not in used]
        out = paired + leftovers
        out.sort(key=lambda r: str(r.get("closed_at") or ""), reverse=True)
        return out[:n]

    def ensure_isolated_leverage(
        self,
        symbol: str = LIVE_SYMBOL,
        leverage: float = LIVE_MAX_LEVERAGE,
        *,
        side: Optional[str] = None,
    ) -> dict[str, Any]:
        lev = max(1, int(min(float(leverage), LIVE_MAX_LEVERAGE)))
        position_type = _mexc_position_type(side)
        direction = "short" if position_type == 2 else "long"
        result = {
            "ok": True,
            "leverage": lev,
            "marginMode": LIVE_MARGIN_MODE,
            "direction": direction,
        }
        if not self.can_place_live() and self._exchange is None:
            return {**result, "dry_run": True}
        sym = self._ccxt_sym(symbol)
        try:
            if hasattr(self.exchange, "set_margin_mode"):
                self.exchange.set_margin_mode(
                    LIVE_MARGIN_MODE, sym, {"leverage": lev, "direction": direction}
                )
        except Exception as exc:  # noqa: BLE001
            if not (_leverage_already_set(exc) or _ccxt_parse_bug(exc)):
                raise
        try:
            self.exchange.set_leverage(
                lev,
                sym,
                {
                    "openType": _MEXC_OPEN_TYPE[LIVE_MARGIN_MODE],
                    "positionType": position_type,
                },
            )
        except Exception as exc:  # noqa: BLE001
            if not _leverage_already_set(exc):
                raise
        return result

    def flatten_market(self, symbol: str = LIVE_SYMBOL) -> dict[str, Any]:
        """Cancel working orders and reduce-only market close. Never withdraws."""
        cancelled: list[Any] = []
        closed: list[Any] = []
        for order in self.fetch_open_orders(symbol):
            oid = order.get("id")
            if not oid:
                continue
            cancelled.append(self.cancel_order(symbol, str(oid)))
        for pos in self.fetch_positions(symbol):
            qty = abs(float(pos.get("contracts") or 0))
            if qty <= 0:
                continue
            side_pos = str(pos.get("side") or "").lower()
            close_side = "sell" if side_pos in ("long", "buy") else "buy"
            closed.append(
                self.create_order(
                    symbol=symbol,
                    side=close_side,
                    order_type="market",
                    amount=qty,
                    reduce_only=True,
                )
            )
        return {
            "ok": True,
            "cancelled": cancelled,
            "closed": closed,
            "withdraw": False,
        }

    def withdraw(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        raise WithdrawDisabled("WITHDRAW NEVER — MexcCcxtBroker cannot move funds off MEXC.")

    def transfer(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        raise WithdrawDisabled("TRANSFER NEVER — MexcCcxtBroker cannot move funds.")

    def amount_from_notional(self, notional_usd: float, price: float) -> float:
        """Convert 2% notional to ccxt amount (base). Precision via exchange when loaded."""
        if price <= 0:
            return 0.0
        qty = float(notional_usd) / float(price)
        ex = self._exchange
        if ex is not None and hasattr(ex, "amount_to_precision"):
            try:
                return float(ex.amount_to_precision(self.ccxt_symbol, qty))
            except Exception:
                return qty
        return qty

    def _ccxt_sym(self, symbol: str) -> str:
        s = (symbol or self.venue_symbol).upper().replace("_", "")
        if s in (LIVE_SYMBOL, "BTCUSDT.P", "BTC-USDT-SWAP"):
            return LIVE_CCXT_SYMBOL
        if "/" in (symbol or ""):
            return symbol
        if s.endswith("USDT"):
            base = s[: -len("USDT")]
            return f"{base}/USDT:USDT"
        return symbol
