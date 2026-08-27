"""Always-on H8b live runner — public 5m + ccxt.mexc under HARD CAPS.

Watch/arm is allowed without keys. create_order only when:
- --live-orders (or EXECUTION_MODE=live with keys)
- evaluate_live_entry approves full 2% size
- never withdraw, never other strategies, never margin-cap downsize
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from crypto_perp_bot.config.settings import Settings, get_settings
from crypto_perp_bot.execution.mexc_ccxt import MexcCcxtBroker
from crypto_perp_bot.kill_switch.switch import KillSwitch
from crypto_perp_bot.live.caps import (
    LIVE_BE_R,
    LIVE_CAPS,
    LIVE_CCXT_SYMBOL,
    LIVE_DAILY_KILL_PCT,
    LIVE_MAKER_FEE,
    LIVE_MARGIN_MODE,
    LIVE_MAX_ENTRIES_PER_UTC_DAY,
    LIVE_MAX_LEVERAGE,
    LIVE_MAX_SPREAD_BPS,
    LIVE_MIN_EQUITY_TO_ENTER,
    LIVE_RISK_PCT,
    LIVE_SIGNAL,
    LIVE_STRATEGY_ID,
    LIVE_SYMBOL,
    LIVE_TAKER_FEE,
    LIVE_TIME_STOP_MINUTES,
    LIVE_TP_R,
    EntryGateDecision,
    computed_book_flag,
    entry_readiness,
    evaluate_live_entry,
)
from crypto_perp_bot.live.curve import (
    build_live_equity_curve,
    normalize_equity_point,
    point_equity,
)
from crypto_perp_bot.market_data.live_public import LivePublicSnapshot, fetch_live_public
from crypto_perp_bot.models import Candle, IntentAction, OrderBookSnapshot, Side
from crypto_perp_bot.persistence.store import Store
from crypto_perp_bot.strategy_adapter.h8b_fib_15m import H8bFib15m

SESSION_META_KEY = "h8b_live_session"
POLL_SECONDS = 15.0
FetchPublic = Callable[..., LivePublicSnapshot]


def _as_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def live_h8b_strategy() -> H8bFib15m:
    """Paper-PASS H8b 15m maker, live fee tip 0.06 / 0.08."""
    return H8bFib15m(
        size_usd=0.0,
        leverage=LIVE_MAX_LEVERAGE,
        max_spread_bps=LIVE_MAX_SPREAD_BPS,
        taker_fee=LIVE_TAKER_FEE,
        maker_fee=LIVE_MAKER_FEE,
        allow_hybrid_add=False,
        risk_pct=LIVE_RISK_PCT,
        fill_on_signal=False,
    )


class H8bLiveSession:
    """Singleton-friendly always-on H8b live loop (VPS or Mac). Cloud: watch only."""

    def __init__(
        self,
        *,
        settings: Optional[Settings] = None,
        broker: Optional[MexcCcxtBroker] = None,
        fetch_public: Optional[FetchPublic] = None,
        allow_live_orders: bool = False,
        allow_smoke_1_contract: bool = False,
        dry_run: Optional[bool] = None,
        store: Optional[Store] = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.symbol = LIVE_SYMBOL
        self.allow_smoke_1_contract = bool(allow_smoke_1_contract)
        env_live = str(os.environ.get("EXECUTION_MODE", self.settings.execution_mode)).lower()
        want_live = bool(allow_live_orders) or env_live == "live"
        keys = (self.settings.mexc_api_key or "", self.settings.mexc_api_secret or "")
        if broker is not None:
            self.broker = broker
        else:
            # Cloud has no secrets: dry_run stays on unless keys + flag.
            auto_dry = True if dry_run is None else bool(dry_run)
            if want_live and keys[0] and keys[1] and dry_run is None:
                auto_dry = False
            self.broker = MexcCcxtBroker(
                api_key=keys[0],
                secret=keys[1],
                dry_run=auto_dry,
                allow_live_orders=bool(want_live and keys[0] and keys[1] and not auto_dry),
            )
        self.fetch_public = fetch_public or fetch_live_public
        self.strategy = live_h8b_strategy()
        db = self.settings.resolved_db_path()
        self.store = store or Store(db)
        self.kill = KillSwitch(daily_loss_kill_pct=LIVE_DAILY_KILL_PCT, client=self.broker)
        if self.store.get_bool("h8b_live_halted"):
            self.kill.halted = True
            self.kill.halt_reason = self.store.get_meta("h8b_live_halt_reason") or "persisted halt"

        self.venue = ""
        self.venue_label = "public 5m (venue pending)"
        self.last_error = ""
        self.last_bar_ts: Optional[str] = None
        self.last_step_at: Optional[str] = None
        self.last_gate: Optional[dict[str, Any]] = None
        self.last_action = ""
        self.loop_running = False
        self.want_running = False
        self.pause_kind = ""
        self.day_start_equity: Optional[float] = None
        self.live_entries_today = 0
        self.working_order_id: Optional[str] = None
        self.live_equity: Optional[float] = None
        self.available_margin: Optional[float] = None
        self.equity_curve: list[Any] = []
        self._open_trades: list[dict[str, Any]] = []
        self._recent_fills: list[dict[str, Any]] = []
        self._dash_book_at = 0.0
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._restore()

    def _restore(self) -> None:
        raw = self.store.get_meta(SESSION_META_KEY)
        state: dict[str, Any] = {}
        if raw:
            try:
                state = json.loads(raw)
            except json.JSONDecodeError:
                state = {}
        self.want_running = bool(state.get("want_running"))
        self.venue = str(state.get("venue") or "")
        self.venue_label = str(state.get("venue_label") or self.venue_label)
        self.last_bar_ts = state.get("last_bar_ts")
        self.last_error = str(state.get("last_error") or "")
        self.pause_kind = str(state.get("pause_kind") or "")
        self.working_order_id = state.get("working_order_id")
        self.live_entries_today = int(state.get("live_entries_today") or 0)
        dse = state.get("day_start_equity")
        self.day_start_equity = float(dse) if dse is not None else None
        curve = state.get("equity_curve") or []
        self.equity_curve = [
            p for p in (normalize_equity_point(x) for x in curve) if p is not None
        ][-200:]
        self.strategy.import_state(state.get("h8b"))
        if self.kill.halted and not self.pause_kind:
            reason = (self.kill.halt_reason or "").lower()
            if "paused" in reason:
                self.pause_kind = "user"
            elif "daily" in reason or "kill" in reason:
                self.pause_kind = "daily_kill"

    def persist_session(self) -> None:
        payload = {
            "want_running": bool(self.want_running),
            "venue": self.venue,
            "venue_label": self.venue_label,
            "last_bar_ts": self.last_bar_ts,
            "last_error": self.last_error,
            "pause_kind": self.pause_kind,
            "working_order_id": self.working_order_id,
            "live_entries_today": int(self.live_entries_today),
            "day_start_equity": self.day_start_equity,
            "equity_curve": list(self.equity_curve[-200:]),
            "strategy": LIVE_STRATEGY_ID,
            "signal": LIVE_SIGNAL,
            "paper": False,
            "live_watch": True,
            "create_order_enabled": self.broker.can_place_live(),
            "h8b": self.strategy.export_state(),
            "caps": LIVE_CAPS,
            "last_gate": self.last_gate,
        }
        self.store.set_meta(SESSION_META_KEY, json.dumps(payload, default=str))
        self.store.set_meta("h8b_live_halted", "true" if self.kill.halted else "false")
        self.store.set_meta("h8b_live_halt_reason", self.kill.halt_reason or "")

    def start(self) -> dict[str, Any]:
        with self._lock:
            if self.pause_kind == "user":
                self.kill.reset(allow=True)
                self.pause_kind = ""
            self.want_running = True
            self.last_error = ""
            self.persist_session()
            if self._thread is None or not self._thread.is_alive():
                self._stop.clear()
                self._thread = threading.Thread(
                    target=self._loop, name="h8b-live", daemon=True
                )
                self._thread.start()
            self.loop_running = True
            return {
                "ok": True,
                "running": True,
                "strategy": "H8b",
                "signal": LIVE_SIGNAL,
                "create_order_enabled": self.broker.can_place_live(),
                "dry_run": self.broker.dry_run,
                "caps": LIVE_CAPS,
                "note": self._start_note(),
            }

    def _start_note(self) -> str:
        if self.broker.can_place_live():
            return (
                "H8b live armed — create_order when equity ≥ $1000 and this "
                "setup's 2% margin fits (tight stops skip that signal). Withdraw never."
            )
        return (
            "H8b live watch armed — signals + dashboard only. "
            "create_order blocked (no keys, dry-run, or --live-orders off)."
        )

    def pause(self, reason: str = "paused from live dashboard/CLI") -> dict[str, Any]:
        with self._lock:
            self.kill.trigger(reason)
            self.pause_kind = "user"
            self.persist_session()
            return {
                "ok": True,
                "paused": True,
                "note": "New live entries paused. Open position (if any) stays open.",
            }

    def resume(self) -> dict[str, Any]:
        with self._lock:
            self.kill.reset(allow=True)
            self.pause_kind = ""
            self.want_running = True
            self.persist_session()
            if self._thread is None or not self._thread.is_alive():
                self._stop.clear()
                self._thread = threading.Thread(
                    target=self._loop, name="h8b-live", daemon=True
                )
                self._thread.start()
            self.loop_running = True
            return {"ok": True, "paused": False, "note": "H8b live resumed (caps still on)."}

    def flatten(self, reason: str = "manual flatten", symbol: str | None = None) -> dict[str, Any]:
        with self._lock:
            self.kill.trigger(reason)
            self.pause_kind = "user"
            result = {"ok": True, "flattened": False, "dry_run": True}
            target = (symbol or self.symbol or "").upper() or self.symbol
            try:
                result = self.broker.flatten_market(target)
            except Exception as exc:  # noqa: BLE001
                self.last_error = str(exc)
                result = {"ok": False, "error": str(exc)}
            if target == self.symbol:
                self.working_order_id = None
            self.strategy._pending.pop(target, None)
            self.persist_session()
            result["halted"] = True
            result["reason"] = reason
            result["symbol"] = target
            result["withdraw"] = False
            return result

    def stop_loop(self) -> None:
        self._stop.set()
        self.loop_running = False

    def _loop(self) -> None:
        self.loop_running = True
        while not self._stop.is_set() and self.want_running:
            try:
                self.step()
            except Exception as exc:  # noqa: BLE001
                self.last_error = str(exc)
                try:
                    self.persist_session()
                except Exception:
                    pass
            self._stop.wait(POLL_SECONDS)
        self.loop_running = False

    def _refresh_account(self) -> None:
        snap = self.broker.fetch_balance()
        self.live_equity = snap.equity
        self.available_margin = snap.available_margin
        self._note_equity()

    def _note_equity(self) -> None:
        if self.live_equity is None:
            return
        eq = round(float(self.live_equity), 2)
        now = datetime.now(timezone.utc).isoformat()
        if not self.equity_curve:
            if self.day_start_equity is not None:
                d0 = round(float(self.day_start_equity), 2)
                if abs(d0 - eq) >= 0.01:
                    midnight = datetime.now(timezone.utc).replace(
                        hour=0, minute=0, second=0, microsecond=0
                    ).isoformat()
                    self.equity_curve.append({"t": midnight, "equity": d0})
            self.equity_curve.append({"t": now, "equity": eq})
            return
        last = point_equity(self.equity_curve[-1])
        if last is None or abs(last - eq) >= 0.01:
            self.equity_curve.append({"t": now, "equity": eq})
            self.equity_curve = self.equity_curve[-200:]

    def _refresh_dashboard_book(self, *, force: bool = False) -> None:
        now = time.monotonic()
        if not force and self._dash_book_at and (now - self._dash_book_at) < 8.0:
            return
        try:
            self._refresh_account()
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)
        try:
            self._open_trades = self.broker.open_trades_for_ui(self.symbol)
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)
            self._open_trades = []
        try:
            self._recent_fills = self.broker.recent_fills_for_ui(n=200, symbol=self.symbol)
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)
            self._recent_fills = []
        self._dash_book_at = now
        try:
            self.persist_session()
        except Exception:
            pass

    def dashboard_snapshot(self) -> dict[str, Any]:
        """Snapshot for the phone page: refresh live book, then extras."""
        self._refresh_dashboard_book()
        return self.snapshot_extra()

    def _maybe_roll_utc_day(self, clock: datetime) -> None:
        day = _as_utc(clock).date()
        stored = self.store.get_meta("h8b_live_utc_day")
        if stored == day.isoformat():
            return
        if self.live_equity is not None:
            self.day_start_equity = float(self.live_equity)
        self.live_entries_today = 0
        if self.kill.halted and self.pause_kind == "daily_kill":
            self.kill.reset(allow=True)
            self.pause_kind = ""
        self.store.set_meta("h8b_live_utc_day", day.isoformat())
        self.strategy._roll_day(day)

    def _check_daily_kill(self) -> bool:
        if self.live_equity is None or self.day_start_equity is None:
            return False
        if self.kill.check_daily_loss(float(self.live_equity), float(self.day_start_equity)):
            self.pause_kind = "daily_kill"
            try:
                self.broker.flatten_market(self.symbol)
            except Exception as exc:  # noqa: BLE001
                self.last_error = str(exc)
            self.working_order_id = None
            self.last_action = "daily_kill_flatten"
            return True
        return False

    def _book_from_snap(self, snap: LivePublicSnapshot, bar: Candle) -> OrderBookSnapshot:
        last = float(bar.close)
        half = (
            snap.book.mid * (snap.book.spread_bps / 10_000.0) / 2.0
            if snap.book.mid
            else last * 0.000075
        )
        book = OrderBookSnapshot(
            symbol=self.symbol,
            bid=last - half,
            ask=last + half,
            bid_depth_10bps_usd=snap.book.bid_depth_10bps_usd,
            ask_depth_10bps_usd=snap.book.ask_depth_10bps_usd,
            volume_24h_usd=snap.book.volume_24h_usd,
            funding_rate=snap.book.funding_rate,
            ts=_as_utc(bar.ts),
        )
        if snap.last_closed_ts and int(_as_utc(bar.ts).timestamp()) == int(
            _as_utc(snap.last_closed_ts).timestamp()
        ):
            return snap.book
        return book

    def _sync_exchange_position(self) -> Optional[Any]:
        from crypto_perp_bot.models import Position, PositionLeg

        rows = self.broker.fetch_positions(self.symbol)
        if not rows:
            return None
        row = rows[0]
        side_s = str(row.get("side") or "").lower()
        side = Side.LONG if side_s in ("long", "buy") else Side.SHORT
        entry = float(row.get("entryPrice") or row.get("entry_price") or 0.0)
        qty = abs(float(row.get("contracts") or 0))
        if entry <= 0 or qty <= 0:
            return None
        live = self.strategy._live.get(self.symbol) or {}
        stop = float(live.get("effective_stop") or live.get("fib786") or 0.0)
        if stop <= 0:
            stop = entry * (0.996 if side == Side.LONG else 1.004)
        pos = Position(
            symbol=self.symbol,
            side=side,
            leverage=min(float(row.get("leverage") or LIVE_MAX_LEVERAGE), LIVE_MAX_LEVERAGE),
            legs=[PositionLeg(entry_price=entry, size=qty, stop_price=stop)],
        )
        return pos

    def _gate_pending(self, pending: dict[str, Any]) -> EntryGateDecision:
        entry = float(pending.get("fib618") or 0.0)
        stop = float(pending.get("fib786") or 0.0)
        return evaluate_live_entry(
            equity=self.live_equity,
            available_margin=self.available_margin,
            entry=entry,
            stop=stop,
            leverage=LIVE_MAX_LEVERAGE,
            allow_smoke_1_contract=self.allow_smoke_1_contract,
            entries_today=self.live_entries_today,
            halted=self.kill.halted,
        )

    def _place_or_log(self, pending: dict[str, Any], gate: EntryGateDecision) -> dict[str, Any]:
        self.last_gate = gate.to_dict()
        side: Side = pending["side"]
        side_s = "buy" if side == Side.LONG else "sell"
        limit = float(pending["fib618"])
        if not gate.approved:
            self.last_action = gate.status
            return {"placed": False, **gate.to_dict()}
        amount = self.broker.amount_from_notional(gate.notional_usd, limit)
        if amount <= 0:
            self.last_action = "skip_zero_amount"
            return {"placed": False, "status": "skip_zero_amount"}
        if not self.broker.can_place_live():
            self.last_action = "watch_dry_run_approved"
            receipt = self.broker.place_order(
                symbol=self.symbol,
                side=side_s,
                type="limit",
                amount=amount,
                price=limit,
            )
            return {"placed": False, "dry_run": True, "receipt": receipt, **gate.to_dict()}
        raw = self.broker.create_order(
            symbol=self.symbol,
            side=side_s,
            order_type="limit",
            amount=amount,
            price=limit,
            leverage=LIVE_MAX_LEVERAGE,
        )
        self.working_order_id = str(raw.get("id") or raw.get("orderId") or "") or None
        self.live_entries_today += 1
        self.last_action = "create_order_limit"
        return {"placed": True, "order": raw, **gate.to_dict()}

    def _maybe_place_from_pending(self) -> Optional[dict[str, Any]]:
        pending = self.strategy._pending.get(self.symbol)
        if not pending:
            return None
        if self.working_order_id:
            return {"already_working": self.working_order_id}
        if self._sync_exchange_position() is not None:
            return {"already_in_position": True}
        gate = self._gate_pending(pending)
        return self._place_or_log(pending, gate)

    def _remember_open_intent(self, intent: Any) -> None:
        """Keep fib618/786 if paper-style fill popped pending before we placed."""
        if self.symbol in self.strategy._pending:
            return
        self.strategy._pending[self.symbol] = {
            "side": intent.side,
            "fib618": float(intent.limit_price or intent.entry_price),
            "fib786": float(intent.stop_price),
            "stop_distance": abs(
                float(intent.limit_price or intent.entry_price) - float(intent.stop_price)
            ),
            "take_profit": intent.take_profit,
            "signal_ts": getattr(intent, "created_at", None),
            "day": None,
            "expected_edge_bps": float(intent.expected_edge_bps or 0.0),
        }

    def _flatten_from_intents(self, intents: list[Any]) -> None:
        closes = [i for i in intents if i.action == IntentAction.CLOSE]
        if not closes:
            return
        if not self.broker.can_place_live():
            self.last_action = "watch_would_flatten"
            self.broker.flatten_market(self.symbol)
            return
        self.broker.flatten_market(self.symbol)
        self.working_order_id = None
        self.strategy._live.pop(self.symbol, None)
        self.last_action = f"flattened:{closes[0].meta.get('reason')}"

    def _cancel_invalid_pending(self, bar: Candle, clock: datetime) -> None:
        pending = self.strategy._pending.get(self.symbol)
        if not pending:
            return
        from crypto_perp_bot.strategy_adapter.h8b_fib_15m import pending_invalidated

        side = pending["side"]
        fib786 = float(pending["fib786"])
        sig = pending.get("signal_ts")
        expired = False
        if sig is not None:
            age = (_as_utc(clock) - _as_utc(sig)).total_seconds() / 60.0
            expired = age >= LIVE_TIME_STOP_MINUTES
        if expired or pending_invalidated(side, fib786, bar):
            if self.working_order_id and self.broker.can_place_live():
                try:
                    self.broker.cancel_order(self.symbol, self.working_order_id)
                except Exception as exc:  # noqa: BLE001
                    self.last_error = str(exc)
            self.working_order_id = None
            self.strategy._pending.pop(self.symbol, None)
            self.last_action = "pending_cancelled"

    def step(self, snap: Optional[LivePublicSnapshot] = None) -> dict[str, Any]:
        with self._lock:
            if snap is None:
                snap = self.fetch_public(self.symbol, limit=300)
            self.venue = snap.venue
            self.venue_label = snap.venue_label
            self._refresh_account()
            candles = list(snap.candles_5m)
            if not candles:
                return {"ok": False, "reason": "no_closed_bars"}
            clock = _as_utc(snap.last_closed_ts or candles[-1].ts)
            self._maybe_roll_utc_day(clock)
            if self._check_daily_kill():
                self.persist_session()
                return {
                    "ok": True,
                    "halted": True,
                    "status": "daily_kill",
                    "equity": self.live_equity,
                }

            last_done = None
            if self.last_bar_ts:
                try:
                    last_done = datetime.fromisoformat(self.last_bar_ts)
                except ValueError:
                    last_done = None

            if last_done is None:
                self.last_bar_ts = clock.isoformat()
                self.last_step_at = datetime.now(timezone.utc).isoformat()
                self.last_action = "armed_wait_next_bar"
                self.persist_session()
                return {
                    "ok": True,
                    "armed": True,
                    "last_bar_ts": self.last_bar_ts,
                    "create_order_enabled": self.broker.can_place_live(),
                    "note": "H8b live armed on latest closed 5m — waiting for the next bar.",
                }

            new_bars = [c for c in candles if _as_utc(c.ts) > _as_utc(last_done)]
            processed = 0
            for bar in new_bars:
                hist = [c for c in candles if _as_utc(c.ts) <= _as_utc(bar.ts)]
                self._process_bar(hist, bar, snap)
                self.last_bar_ts = _as_utc(bar.ts).isoformat()
                processed += 1

            # Re-check pending every poll (top-up can clear defer_until_topup).
            if not new_bars:
                self._maybe_place_from_pending()

            self.last_step_at = datetime.now(timezone.utc).isoformat()
            self.persist_session()
            return {
                "ok": True,
                "processed": processed,
                "last_bar_ts": self.last_bar_ts,
                "venue": self.venue,
                "equity": self.live_equity,
                "available_margin": self.available_margin,
                "halted": self.kill.halted,
                "last_action": self.last_action,
                "last_gate": self.last_gate,
                "create_order_enabled": self.broker.can_place_live(),
            }

    def _process_bar(self, hist: list[Candle], bar: Candle, snap: LivePublicSnapshot) -> None:
        clock = _as_utc(bar.ts)
        book = self._book_from_snap(snap, bar)
        pos = self._sync_exchange_position()
        skip_new = bool(self.kill.halted)
        intents = self.strategy.on_bar(
            self.symbol,
            hist,
            book,
            position=pos,
            unlocked_leverage=LIVE_MAX_LEVERAGE,
            clock=clock,
        )
        if skip_new:
            self.strategy._pending.pop(self.symbol, None)
        self._cancel_invalid_pending(bar, clock)
        if pos is not None:
            self._flatten_from_intents(intents)
            return
        for intent in intents:
            if intent.action == IntentAction.OPEN:
                self._remember_open_intent(intent)
        if not skip_new:
            self._maybe_place_from_pending()

    def snapshot_extra(self) -> dict[str, Any]:
        pending = self.strategy.pending_summary()
        pend0 = pending[0] if pending else {}
        ready = entry_readiness(
            equity=self.live_equity,
            available_margin=self.available_margin,
            entry=pend0.get("limit"),
            stop=pend0.get("stop"),
            halted=self.kill.halted,
            entries_today=int(self.live_entries_today),
            dry_run=self.broker.dry_run,
        )
        profit_today = None
        if self.live_equity is not None and self.day_start_equity is not None:
            profit_today = round(float(self.live_equity) - float(self.day_start_equity), 2)
        acct = {
            "equity": self.live_equity,
            "available_margin": self.available_margin,
            "day_start_equity": self.day_start_equity,
        }
        return {
            "strategy": "H8b",
            "strategy_id": LIVE_STRATEGY_ID,
            "signal": LIVE_SIGNAL,
            "ccxt_symbol": LIVE_CCXT_SYMBOL,
            "client": self.broker.client_name,
            "paper": False,
            "live_watch": True,
            "create_order_enabled": self.broker.can_place_live(),
            "dry_run": self.broker.dry_run,
            "has_keys": self.broker.has_keys(),
            "venue": self.venue,
            "venue_label": self.venue_label,
            "symbol": self.symbol,
            "running": bool(self.loop_running and self.want_running),
            "want_running": bool(self.want_running),
            "last_bar_ts": self.last_bar_ts,
            "last_step_at": self.last_step_at,
            "last_error": self.last_error,
            "last_action": self.last_action,
            "last_gate": self.last_gate,
            "pending_limits": pending,
            "entries_today": int(self.live_entries_today),
            "strategy_signals_today": int(getattr(self.strategy, "_entries_today", 0)),
            "pause_kind": self.pause_kind,
            "halted": self.kill.halted,
            "halt_reason": self.kill.halt_reason,
            "account": acct,
            "equity": self.live_equity,
            "profit_today": profit_today,
            "open_trades": list(self._open_trades),
            "recent_fills": list(self._recent_fills),
            "fills_total": len(self._recent_fills),
            "fills_limit": 200,
            "equity_curve": build_live_equity_curve(
                stored=self.equity_curve,
                fills=self._recent_fills,
                day_start=self.day_start_equity,
                live_equity=self.live_equity,
            ),
            "entry_readiness": ready,
            "computed_book": computed_book_flag(
                equity=self.live_equity,
                available_margin=self.available_margin,
                entry=pend0.get("limit"),
                stop=pend0.get("stop"),
                halted=self.kill.halted,
                entries_today=int(self.live_entries_today),
                dry_run=self.broker.dry_run,
            ),
            "can_enter": bool(ready.get("can_enter")),
            "account_unlocked": bool(ready.get("account_unlocked")),
            "equity_floor": LIVE_MIN_EQUITY_TO_ENTER,
            "caps": LIVE_CAPS,
            "fees": {
                "maker": LIVE_MAKER_FEE,
                "taker": LIVE_TAKER_FEE,
                "maker_verified": False,
                "taker_verified": True,
            },
            "risk_pct": LIVE_RISK_PCT,
            "leverage": LIVE_MAX_LEVERAGE,
            "margin_mode": LIVE_MARGIN_MODE,
            "tp_r": LIVE_TP_R,
            "be_r": LIVE_BE_R,
            "time_stop_minutes": LIVE_TIME_STOP_MINUTES,
            "max_entries_per_day": LIVE_MAX_ENTRIES_PER_UTC_DAY,
            "hybrid": False,
            "withdraw": False,
        }


_SESSION: Optional[H8bLiveSession] = None
_SESSION_LOCK = threading.Lock()


def get_live_session(**kwargs: Any) -> H8bLiveSession:
    global _SESSION
    with _SESSION_LOCK:
        if _SESSION is None:
            _SESSION = H8bLiveSession(**kwargs)
        return _SESSION


def reset_live_session_for_tests() -> None:
    global _SESSION
    with _SESSION_LOCK:
        if _SESSION is not None:
            _SESSION.want_running = False
            _SESSION.stop_loop()
        _SESSION = None
