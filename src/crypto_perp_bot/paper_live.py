"""Multi-day H8b LIVE PAPER loop — public 5m + paper fills. LIVE keys locked."""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from typing import Any, Optional

from crypto_perp_bot.bot import PerpBot
from crypto_perp_bot.config.settings import Settings, get_settings
from crypto_perp_bot.market_data.historical import FundingStamp
from crypto_perp_bot.market_data.live_public import LivePublicSnapshot, fetch_live_public
from crypto_perp_bot.models import IntentAction, Side
from crypto_perp_bot.risk_engine.engine import edge_survives_fees
from crypto_perp_bot.strategy_adapter.h8b_fib_15m import (
    H8B_MAKER_FEE,
    H8B_TAKER_FEE,
    H8bFib15m,
    SYMBOL as H8B_SYMBOL,
)

SESSION_META_KEY = "h8b_paper_session"
POLL_SECONDS = 15.0


class _LiveBookOverlay:
    """Prefer the last public BTC book so dashboard marks are not random-walk."""

    def __init__(self, fallback) -> None:
        self._fallback = fallback
        self.book = None
        self.seed = getattr(fallback, "seed", None)

    def snapshot(self, symbol: str, **kwargs):
        if (
            self.book is not None
            and str(symbol).upper().replace("_", "") == self.book.symbol
        ):
            return self.book
        return self._fallback.snapshot(symbol, **kwargs)

    def mid(self, symbol: str) -> float:
        if (
            self.book is not None
            and str(symbol).upper().replace("_", "") == self.book.symbol
        ):
            return float(self.book.mid)
        return self._fallback.mid(symbol)

    def __getattr__(self, name: str):
        return getattr(self._fallback, name)


def h8b_paper_settings(base: Optional[Settings] = None) -> Settings:
    """H8b paper fees / 2% risk. EXECUTION_MODE forced to paper."""
    os.environ["EXECUTION_MODE"] = "paper"
    src = base or get_settings()
    return src.model_copy(
        update={
            "execution_mode": "paper",
            "max_risk_pct": 0.02,
            "maker_fee": H8B_MAKER_FEE,
            "taker_fee": H8B_TAKER_FEE,
        }
    )


def _as_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


class H8bPaperSession:
    """Singleton-friendly live paper runner used by the dashboard Start path."""

    def __init__(self, *, settings: Optional[Settings] = None) -> None:
        os.environ.setdefault("EXECUTION_MODE", "paper")
        self.settings = h8b_paper_settings(settings)
        self.bot = PerpBot(
            settings=self.settings,
            strategy_name=H8bFib15m.name,
            seed=0,
        )
        self.bot.risk.max_risk_pct = 0.02
        self.bot.risk.set_unlocked_leverage(3.0)
        if hasattr(self.bot.strategy, "leverage"):
            self.bot.strategy.leverage = 3.0
        self.bot.feed = _LiveBookOverlay(self.bot.feed)
        self.symbol = H8B_SYMBOL
        self.venue = ""
        self.venue_label = "public 5m (venue pending)"
        self.last_error = ""
        self.last_bar_ts: Optional[str] = None
        self.last_step_at: Optional[str] = None
        self.loop_running = False
        self.want_running = False
        self.pause_kind = ""  # user | daily_kill | ""
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._last_funding_ts: Optional[datetime] = None
        self._restore()

    def _restore(self) -> None:
        raw = self.bot.store.get_meta(SESSION_META_KEY)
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
        lf = state.get("last_funding_ts")
        if lf:
            try:
                self._last_funding_ts = datetime.fromisoformat(lf)
            except ValueError:
                self._last_funding_ts = None
        strat = self.bot.strategy
        if isinstance(strat, H8bFib15m):
            strat.import_state(state.get("h8b"))
        if self.bot.kill.halted and not self.pause_kind:
            reason = (self.bot.kill.halt_reason or "").lower()
            if "paused" in reason:
                self.pause_kind = "user"
            elif "daily" in reason or "kill" in reason:
                self.pause_kind = "daily_kill"

    def persist_session(self) -> None:
        strat = self.bot.strategy
        h8b_state = strat.export_state() if isinstance(strat, H8bFib15m) else {}
        payload = {
            "want_running": bool(self.want_running),
            "venue": self.venue,
            "venue_label": self.venue_label,
            "last_bar_ts": self.last_bar_ts,
            "last_error": self.last_error,
            "pause_kind": self.pause_kind,
            "last_funding_ts": self._last_funding_ts.isoformat() if self._last_funding_ts else None,
            "strategy": H8bFib15m.name,
            "paper": True,
            "live_locked": True,
            "h8b": h8b_state,
        }
        self.bot.store.set_meta(SESSION_META_KEY, json.dumps(payload))
        self.bot.persist_runtime()

    def _clear_demo_if_needed(self) -> None:
        fills = self.bot.store.list_closed_trades(n=20)
        opens = self.bot.store.list_open_positions()
        demo_fills = any((t.get("meta") or {}).get("demo") for t in fills)
        demo_open = any((o.get("live") or {}).get("demo") for o in opens)
        if not demo_fills and not demo_open:
            return
        store = self.bot.store
        store.clear_open_positions()
        with store._connect() as conn:
            conn.execute("DELETE FROM closed_trades")
            conn.execute(
                "INSERT INTO bot_meta(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                ("closed_trade_count", "0"),
            )
        eq = float(self.settings.paper_equity)
        store.set_meta("equity", f"{eq:.4f}")
        store.set_meta("day_start_equity", f"{eq:.4f}")
        self.bot.equity = eq
        self.bot.day_start_equity = eq
        self.bot.matcher.clear_positions()
        self.bot._open_entry_fees.clear()
        if hasattr(self.bot.strategy, "_live"):
            self.bot.strategy._live.clear()
        if isinstance(self.bot.strategy, H8bFib15m):
            self.bot.strategy._pending.clear()
            self.bot.strategy._entries_today = 0

    def start(self) -> dict[str, Any]:
        with self._lock:
            os.environ["EXECUTION_MODE"] = "paper"
            self._clear_demo_if_needed()
            if self.pause_kind == "user":
                self.bot.kill.reset(allow=True)
                self.pause_kind = ""
            self.want_running = True
            self.last_error = ""
            self.persist_session()
            if self._thread is None or not self._thread.is_alive():
                self._stop.clear()
                self._thread = threading.Thread(
                    target=self._loop, name="h8b-paper-live", daemon=True
                )
                self._thread.start()
            self.loop_running = True
            return {
                "ok": True,
                "running": True,
                "strategy": "H8b",
                "paper": True,
                "live_locked": True,
                "note": "H8b paper started — public 5m + simulated fills. LIVE LOCKED.",
            }

    def pause(self, reason: str = "paused from dashboard") -> dict[str, Any]:
        with self._lock:
            self.bot.kill.trigger(reason)
            self.pause_kind = "user"
            self.persist_session()
            return {
                "ok": True,
                "paused": True,
                "note": "New paper entries paused. Open paper trades stay open.",
            }

    def resume(self) -> dict[str, Any]:
        with self._lock:
            self.bot.kill.reset(allow=True)
            self.pause_kind = ""
            self.want_running = True
            self.persist_session()
            if self._thread is None or not self._thread.is_alive():
                self._stop.clear()
                self._thread = threading.Thread(
                    target=self._loop, name="h8b-paper-live", daemon=True
                )
                self._thread.start()
            self.loop_running = True
            return {"ok": True, "paused": False, "note": "H8b paper resumed. LIVE LOCKED."}

    def exit_position(self, symbol: Optional[str] = None) -> dict[str, Any]:
        with self._lock:
            snap = None
            try:
                snap = fetch_live_public(self.symbol, limit=50)
                self._apply_venue(snap)
            except Exception as exc:  # noqa: BLE001
                self.last_error = str(exc)
            symbols = [symbol] if symbol else list(self.bot.matcher.positions.keys())
            closed = []
            for sym in symbols:
                if sym not in self.bot.matcher.positions:
                    continue
                book = snap.book if snap is not None else self.bot.feed.snapshot(sym)
                trade = self.bot._realize_close(sym, book, meta={"reason": "dashboard_exit"})
                if trade:
                    closed.append({"symbol": sym, "pnl": trade.get("pnl")})
            self.persist_session()
            return {
                "ok": True,
                "closed": closed,
                "note": "Closed paper trade(s). No real money moved.",
            }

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

    def _apply_venue(self, snap: LivePublicSnapshot) -> None:
        self.venue = snap.venue
        self.venue_label = snap.venue_label

    def _maybe_roll_utc_day(self, clock: datetime) -> None:
        day = _as_utc(clock).date()
        stored = self.bot.store.get_meta("h8b_utc_day")
        if stored == day.isoformat():
            return
        self.bot.day_start_equity = self.bot.equity
        if self.bot.kill.halted and self.pause_kind == "daily_kill":
            self.bot.kill.reset(allow=True)
            self.pause_kind = ""
        self.bot.store.set_meta("h8b_utc_day", day.isoformat())
        if isinstance(self.bot.strategy, H8bFib15m):
            self.bot.strategy._roll_day(day)

    def _apply_funding(self, events: list[FundingStamp], clock: datetime) -> float:
        paid = 0.0
        last = self._last_funding_ts
        for ev in events:
            ts = _as_utc(ev.ts)
            if ts > clock:
                continue
            if last is not None and ts <= last:
                continue
            for pos in list(self.bot.matcher.positions.values()):
                notional = abs(pos.avg_entry * pos.total_size)
                if pos.side == Side.LONG:
                    payment = notional * float(ev.rate)
                else:
                    payment = -notional * float(ev.rate)
                self.bot.equity -= payment
                paid += payment
            last = ts if last is None else max(last, ts)
        if last is not None:
            self._last_funding_ts = last
        return paid

    def _size_open(self, intent) -> bool:
        from crypto_perp_bot.risk_engine.engine import stop_distance_frac

        if intent.action != IntentAction.OPEN:
            return True
        if self.bot.matcher.positions:
            return False
        entry = float(intent.limit_price or intent.entry_price)
        stop = float(intent.stop_price)
        if entry <= 0:
            return False
        stop_d = stop_distance_frac(entry, stop)
        # Honest RT: maker-in + taker-out (stops are taker)
        fee = float(self.settings.maker_fee) + float(self.settings.taker_fee)
        denom = stop_d + fee
        if denom <= 1e-12:
            return False
        intent.size_usd = (self.bot.equity * self.settings.max_risk_pct) / denom
        intent.leverage = 3.0
        intent.entry_price = entry
        if intent.size_usd <= 0:
            return False
        if intent.expected_edge_bps > 0 and not edge_survives_fees(
            intent.expected_edge_bps,
            intent.is_maker,
            self.settings.maker_fee,
            self.settings.taker_fee,
        ):
            # H8b already gates 2.5R vs 14 bp floor; keep risk engine as a backstop
            return False
        return True

    def step(self, snap: Optional[LivePublicSnapshot] = None) -> dict[str, Any]:
        with self._lock:
            if snap is None:
                snap = fetch_live_public(self.symbol, limit=300)
            self._apply_venue(snap)
            if hasattr(self.bot.feed, "book"):
                self.bot.feed.book = snap.book
            candles = list(snap.candles_5m)
            if not candles:
                return {"ok": False, "reason": "no_closed_bars"}
            clock = _as_utc(snap.last_closed_ts or candles[-1].ts)
            self._maybe_roll_utc_day(clock)
            self._apply_funding(snap.funding, clock)

            last_done = None
            if self.last_bar_ts:
                try:
                    last_done = datetime.fromisoformat(self.last_bar_ts)
                except ValueError:
                    last_done = None

            # First start: mark the latest closed bar so we do not replay history.
            if last_done is None:
                self.last_bar_ts = clock.isoformat()
                self.last_step_at = datetime.now(timezone.utc).isoformat()
                self.persist_session()
                return {
                    "ok": True,
                    "armed": True,
                    "last_bar_ts": self.last_bar_ts,
                    "venue": self.venue,
                    "note": "H8b paper armed on latest closed 5m — waiting for the next bar.",
                }

            new_bars = [c for c in candles if _as_utc(c.ts) > _as_utc(last_done)]
            processed = 0
            for bar in new_bars:
                hist = [c for c in candles if _as_utc(c.ts) <= _as_utc(bar.ts)]
                self._process_bar(hist, bar, snap)
                self.last_bar_ts = _as_utc(bar.ts).isoformat()
                processed += 1

            self.last_step_at = datetime.now(timezone.utc).isoformat()
            self.persist_session()
            return {
                "ok": True,
                "processed": processed,
                "last_bar_ts": self.last_bar_ts,
                "venue": self.venue,
                "equity": self.bot.equity,
                "halted": self.bot.kill.halted,
            }

    def _process_bar(
        self, hist: list, bar, snap: LivePublicSnapshot
    ) -> None:
        bot = self.bot
        clock = _as_utc(bar.ts)
        last = float(bar.close)
        half = (
            snap.book.mid * (snap.book.spread_bps / 10_000.0) / 2.0
            if snap.book.mid
            else last * 0.000075
        )
        from crypto_perp_bot.models import OrderBookSnapshot as OBS

        book = OBS(
            symbol=self.symbol,
            bid=last - half,
            ask=last + half,
            bid_depth_10bps_usd=snap.book.bid_depth_10bps_usd,
            ask_depth_10bps_usd=snap.book.ask_depth_10bps_usd,
            volume_24h_usd=snap.book.volume_24h_usd,
            funding_rate=snap.book.funding_rate,
            ts=clock,
        )
        # Prefer live ticker spread on the latest bar
        if snap.last_closed_ts and int(clock.timestamp()) == int(
            _as_utc(snap.last_closed_ts).timestamp()
        ):
            book = snap.book

        skip_new = bool(bot.kill.halted)
        pos = bot.matcher.positions.get(self.symbol)
        intents = bot.strategy.on_bar(
            self.symbol,
            hist,
            book,
            position=pos,
            unlocked_leverage=3.0,
            clock=clock,
        )
        if pos is not None:
            bot._sync_trail_from_strategy(self.symbol)

        if skip_new:
            intents = [i for i in intents if i.action == IntentAction.CLOSE]

        sized = []
        for intent in intents:
            if intent.action == IntentAction.OPEN:
                if not self._size_open(intent):
                    continue
            if intent.action == IntentAction.ADD:
                continue  # hybrid OFF
            sized.append(intent)

        prev_close = float(hist[-2].close) if len(hist) >= 2 else None
        for intent in sized:
            if intent.action == IntentAction.OPEN:
                ok, _reason, _pos, fill = bot.matcher.try_open(
                    intent,
                    bot.equity,
                    book=book,
                    halted=bot.kill.halted,
                    bar=bar,
                    prev_close=prev_close,
                )
                if ok and fill is not None:
                    bot.equity -= fill.fee
                    bot._open_entry_fees[self.symbol] = fill.fee
                    live = getattr(bot.strategy, "_live", {}).get(self.symbol)
                    if live is not None:
                        live["entry"] = fill.price
                        live["original_size_usd"] = intent.size_usd
                        live["opened_ts"] = clock.isoformat()
                        if fill.price > 0 and live.get("stop_distance"):
                            # Re-anchor 2.5R / stop distance from actual fill, keep fib786 stop.
                            stop = float(intent.stop_price)
                            live["stop_distance"] = abs(fill.price - stop)
                            if intent.side == Side.LONG:
                                live["take_profit"] = fill.price + 2.5 * live["stop_distance"]
                            else:
                                live["take_profit"] = fill.price - 2.5 * live["stop_distance"]
            elif intent.action == IntentAction.CLOSE:
                bot._realize_close(self.symbol, book, meta=intent.meta)

        if bot.kill.check_daily_loss(bot.equity, bot.day_start_equity):
            if self.symbol in bot.matcher.positions:
                bot._realize_close(
                    self.symbol, book, meta={"reason": "daily_kill", "setup": H8bFib15m.name}
                )
            bot.kill.execute(lambda _b: [], {}, bot.kill.halt_reason or "daily loss")
            self.pause_kind = "daily_kill"

    def snapshot_extra(self) -> dict[str, Any]:
        strat = self.bot.strategy
        pending = strat.pending_summary() if isinstance(strat, H8bFib15m) else []
        entries_today = getattr(strat, "_entries_today", 0)
        return {
            "strategy": "H8b",
            "strategy_id": H8bFib15m.name,
            "paper": True,
            "live_locked": True,
            "venue": self.venue,
            "venue_label": self.venue_label,
            "symbol": self.symbol,
            "running": bool(self.loop_running and self.want_running),
            "want_running": bool(self.want_running),
            "last_bar_ts": self.last_bar_ts,
            "last_step_at": self.last_step_at,
            "last_error": self.last_error,
            "pending_limits": pending,
            "entries_today": int(entries_today),
            "pause_kind": self.pause_kind,
            "fees": {"maker": H8B_MAKER_FEE, "taker": H8B_TAKER_FEE},
            "risk_pct": 0.02,
            "leverage": 3.0,
            "hybrid": False,
        }


_SESSION: Optional[H8bPaperSession] = None
_SESSION_LOCK = threading.Lock()


def get_session() -> H8bPaperSession:
    global _SESSION
    with _SESSION_LOCK:
        if _SESSION is None:
            _SESSION = H8bPaperSession()
        return _SESSION


def reset_session_for_tests() -> None:
    global _SESSION
    with _SESSION_LOCK:
        if _SESSION is not None:
            _SESSION.want_running = False
            _SESSION.stop_loop()
        _SESSION = None
