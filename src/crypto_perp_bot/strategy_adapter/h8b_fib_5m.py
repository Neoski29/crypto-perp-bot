"""
H8b — BTCUSDT 5m fib-hold maker reclaim (cloned from 15m; signal TF = 5m).

5m signals from UTC-aligned closed 5m bars. Swing = last N×5m BEFORE
the signal (A/B default N=48; C sweep N=12/18/24). LIMIT @ fib618 maker;
stop fib786; TP +2.5R; BE+fees at +1R. Hybrid OFF.
C: London+NY session [07:00, 20:00) UTC, max 6 entries/UTC day, time-stop 60m.
Paper intents only — never places live orders.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Optional, Sequence

from crypto_perp_bot.models import (
    Candle,
    IntentAction,
    OrderBookSnapshot,
    Position,
    Side,
    TradeIntent,
)
from crypto_perp_bot.strategy_adapter.base import StrategyAdapter
from crypto_perp_bot.strategy_adapter.h8b_fib_15m import (
    BE_R,
    H8B_MAKER_FEE,
    H8B_TAKER_FEE,
    LEVERAGE,
    MAX_SPREAD_BPS,
    MIN_STOP_PCT,
    RT_FEE_FLOOR,
    SYMBOL,
    TIME_STOP_MINUTES,
    TP_R,
    edge_below_fee_floor,
    fib_entry_stop,
    gap_through_limit,
    limit_touched,
    long_reclaim,
    pending_invalidated,
    short_reclaim,
    stop_too_tight,
    swing_high_low,
)
from crypto_perp_bot.strategy_adapter.vwap_funding import be_plus_fees_stop, clamp_stop

SWING_BARS_5M = 48
MAX_ENTRIES_PER_DAY = 1
# London cash open (07:00 UTC / GMT winter) → NY cash close (20:00 UTC / EDT).
# Inclusive start, exclusive end: last in-session 5m open is 19:55 UTC.
SESSION_START_HOUR_UTC = 7
SESSION_END_HOUR_UTC = 20
C_TIME_STOP_MINUTES = 60  # 45–60m band; 60m unless 45m is specified elsewhere
C_MAX_ENTRIES_PER_DAY = 6
C_LOOKBACKS = (12, 18, 24)


def _as_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def _utc_day(ts: datetime) -> date:
    return _as_utc(ts).date()


def is_5m_bar_close(ts: datetime) -> bool:
    """UTC-aligned 5m open (minute % 5 == 0). Feed walks closed bars only."""
    t = _as_utc(ts)
    return t.minute % 5 == 0 and t.second == 0


def in_london_ny_session(
    ts: datetime,
    *,
    start_hour: int = SESSION_START_HOUR_UTC,
    end_hour: int = SESSION_END_HOUR_UTC,
) -> bool:
    """True if UTC clock is in [start_hour, end_hour) — London open→NY close."""
    t = _as_utc(ts)
    minutes = t.hour * 60 + t.minute
    return int(start_hour) * 60 <= minutes < int(end_hour) * 60


def swing_window_5m(bars_5m: Sequence[Candle], n: int = SWING_BARS_5M) -> list[Candle]:
    """Last n closed 5m bars BEFORE the signal (signal = last bar)."""
    prior = list(bars_5m)[:-1]
    return prior[-int(n) :]


class H8bFib5m(StrategyAdapter):
    """BTCUSDT 5m fib-hold maker reclaim. Hybrid OFF. Risk 2% (paper session)."""

    name = "h8b_fib_5m"
    display_name = "H8b-5m"

    def __init__(
        self,
        *,
        size_usd: float = 200.0,
        leverage: float = LEVERAGE,
        max_spread_bps: float = MAX_SPREAD_BPS,
        taker_fee: float = H8B_TAKER_FEE,
        maker_fee: float = H8B_MAKER_FEE,
        allow_hybrid_add: bool = False,
        risk_pct: float = 0.02,
        min_stop_pct: float = MIN_STOP_PCT,
        tp_r: float = TP_R,
        rt_fee_floor: float = RT_FEE_FLOOR,
        time_stop_minutes: int = TIME_STOP_MINUTES,
        max_entries_per_day: int = MAX_ENTRIES_PER_DAY,
        swing_bars: int = SWING_BARS_5M,
        session_filter: bool = False,
        session_start_hour_utc: int = SESSION_START_HOUR_UTC,
        session_end_hour_utc: int = SESSION_END_HOUR_UTC,
    ) -> None:
        self.size_usd = float(size_usd)
        self.leverage = float(leverage)
        self.max_spread_bps = float(max_spread_bps)
        self.taker_fee = float(taker_fee)
        self.maker_fee = float(maker_fee)
        self.allow_hybrid_add = bool(allow_hybrid_add)
        self.risk_pct = float(risk_pct)
        self.min_stop_pct = float(min_stop_pct)
        self.tp_r = float(tp_r)
        self.rt_fee_floor = float(rt_fee_floor)
        self.time_stop_minutes = int(time_stop_minutes)
        self.max_entries_per_day = int(max_entries_per_day)
        self.swing_bars = max(2, int(swing_bars))
        self.session_filter = bool(session_filter)
        self.session_start_hour_utc = int(session_start_hour_utc)
        self.session_end_hour_utc = int(session_end_hour_utc)
        self._live: dict[str, dict[str, Any]] = {}
        self._pending: dict[str, dict[str, Any]] = {}
        self._entries_today = 0
        self._entries_day: Optional[date] = None

    @property
    def time_stop_bars(self) -> int:
        return max(1, int(self.time_stop_minutes) // 5)

    def _in_session(self, ts: datetime) -> bool:
        if not self.session_filter:
            return True
        return in_london_ny_session(
            ts,
            start_hour=self.session_start_hour_utc,
            end_hour=self.session_end_hour_utc,
        )

    def export_state(self) -> dict[str, Any]:
        pending: dict[str, Any] = {}
        for sym, row in self._pending.items():
            pending[sym] = {
                **{k: v for k, v in row.items() if k != "side"},
                "side": row["side"].value if isinstance(row.get("side"), Side) else str(row.get("side")),
                "signal_ts": row["signal_ts"].isoformat() if row.get("signal_ts") else None,
                "day": row["day"].isoformat() if row.get("day") else None,
            }
        return {
            "entries_today": int(self._entries_today),
            "entries_day": self._entries_day.isoformat() if self._entries_day else None,
            "pending": pending,
        }

    def import_state(self, raw: Optional[dict[str, Any]]) -> None:
        if not raw:
            return
        self._entries_today = int(raw.get("entries_today") or 0)
        day = raw.get("entries_day")
        self._entries_day = date.fromisoformat(day) if day else None
        self._pending.clear()
        for sym, row in (raw.get("pending") or {}).items():
            side_s = str(row.get("side") or "long")
            try:
                side = Side(side_s)
            except ValueError:
                continue
            sig = row.get("signal_ts")
            try:
                sig_ts = datetime.fromisoformat(sig) if sig else None
            except ValueError:
                sig_ts = None
            day_s = row.get("day")
            try:
                pday = date.fromisoformat(day_s) if day_s else None
            except ValueError:
                pday = None
            self._pending[sym] = {
                "side": side,
                "fib618": float(row["fib618"]),
                "fib786": float(row["fib786"]),
                "stop_distance": float(row.get("stop_distance") or 0.0),
                "take_profit": float(row["take_profit"]) if row.get("take_profit") is not None else None,
                "swing_high": float(row.get("swing_high") or 0.0),
                "swing_low": float(row.get("swing_low") or 0.0),
                "signal_ts": sig_ts,
                "day": pday,
                "expected_edge_bps": float(row.get("expected_edge_bps") or 0.0),
            }

    def pending_summary(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for sym, p in self._pending.items():
            side = p["side"]
            side_s = side.value if isinstance(side, Side) else str(side)
            rows.append(
                {
                    "symbol": sym,
                    "side": side_s,
                    "limit": float(p["fib618"]),
                    "stop": float(p["fib786"]),
                    "take_profit": p.get("take_profit"),
                    "signal_ts": p["signal_ts"].isoformat() if p.get("signal_ts") else None,
                }
            )
        return rows

    def _roll_day(self, day: date) -> None:
        if self._entries_day != day:
            self._entries_day = day
            self._entries_today = 0
            # Working limits do not survive the UTC day.
            self._pending.clear()

    def on_bar(
        self,
        symbol: str,
        candles: Sequence[Candle],
        book: OrderBookSnapshot,
        *,
        position: Optional[Position] = None,
        unlocked_leverage: float = 3.0,
        clock: Optional[datetime] = None,
        candles_15m: Optional[Sequence[Candle]] = None,
        **_: Any,
    ) -> list[TradeIntent]:
        _ = candles_15m
        if symbol.upper().replace("_", "") != SYMBOL:
            return []
        candles_5m = list(candles)
        if len(candles_5m) < self.swing_bars + 1:
            return []

        now = _as_utc(clock or book.ts or candles_5m[-1].ts)
        self._roll_day(_utc_day(now))
        bar = candles_5m[-1]
        bar_ts = _as_utc(bar.ts)
        prev_close = float(candles_5m[-2].close) if len(candles_5m) >= 2 else None

        if position is not None and position.total_size > 0:
            self._pending.pop(symbol, None)
            return self._manage_open(
                symbol=symbol,
                book=book,
                position=position,
                bar=bar,
                now=now,
            )

        self._live.pop(symbol, None)

        if not self._in_session(bar_ts):
            self._pending.pop(symbol, None)
            return []

        pending_intents = self._maybe_fill_pending(
            symbol=symbol,
            bar=bar,
            prev_close=prev_close,
            now=now,
            book=book,
            unlocked_leverage=unlocked_leverage,
        )
        if pending_intents:
            return pending_intents

        if not is_5m_bar_close(bar_ts):
            return []
        if book.spread_bps > self.max_spread_bps:
            return []
        if self._entries_today >= self.max_entries_per_day:
            return []
        if symbol in self._pending:
            return []

        signal = bar
        window = swing_window_5m(candles_5m, self.swing_bars)
        if len(window) < self.swing_bars:
            return []
        sw = swing_high_low(window)
        if sw is None:
            return []
        swing_high, swing_low, hi_ts, lo_ts = sw
        if lo_ts < hi_ts:
            side = Side.LONG
        elif hi_ts < lo_ts:
            side = Side.SHORT
        else:
            return []

        fib618, fib786 = fib_entry_stop(swing_high, swing_low, side)
        if fib618 <= 0 or fib786 <= 0:
            return []
        if side == Side.LONG and not (fib786 < fib618):
            return []
        if side == Side.SHORT and not (fib786 > fib618):
            return []
        if stop_too_tight(fib618, fib786, self.min_stop_pct):
            return []
        if edge_below_fee_floor(fib618, fib786, tp_r=self.tp_r, floor=self.rt_fee_floor):
            return []
        if side == Side.LONG and not long_reclaim(signal, fib618, fib786):
            return []
        if side == Side.SHORT and not short_reclaim(signal, fib618, fib786):
            return []

        stop_dist = abs(fib618 - fib786)
        if side == Side.LONG:
            take_profit = fib618 + self.tp_r * stop_dist
        else:
            take_profit = fib618 - self.tp_r * stop_dist
        edge_bps = (self.tp_r * stop_dist / fib618) * 10_000.0

        self._pending[symbol] = {
            "side": side,
            "fib618": fib618,
            "fib786": fib786,
            "stop_distance": stop_dist,
            "take_profit": take_profit,
            "swing_high": swing_high,
            "swing_low": swing_low,
            "signal_ts": bar_ts,
            "day": _utc_day(now),
            "expected_edge_bps": edge_bps,
        }
        self._entries_today += 1
        self._entries_day = _utc_day(now)
        return []

    def _maybe_fill_pending(
        self,
        *,
        symbol: str,
        bar: Candle,
        prev_close: Optional[float],
        now: datetime,
        book: OrderBookSnapshot,
        unlocked_leverage: float,
    ) -> list[TradeIntent]:
        pending = self._pending.get(symbol)
        if not pending:
            return []
        side: Side = pending["side"]
        fib618 = float(pending["fib618"])
        fib786 = float(pending["fib786"])
        sig_ts = pending.get("signal_ts")
        if sig_ts is not None:
            age_min = (now - _as_utc(sig_ts)).total_seconds() / 60.0
            if age_min >= self.time_stop_minutes:
                self._pending.pop(symbol, None)
                return []
            # Same 5m that printed the signal — wait for a later bar (no lookahead).
            if int(_as_utc(bar.ts).timestamp()) == int(_as_utc(sig_ts).timestamp()):
                return []

        if pending_invalidated(side, fib786, bar):
            self._pending.pop(symbol, None)
            return []
        if book.spread_bps > self.max_spread_bps:
            return []

        gapped = gap_through_limit(side, fib618, bar, prev_close)
        touched = limit_touched(bar, fib618)
        if not gapped and not touched:
            return []

        stop_dist = float(pending.get("stop_distance") or abs(fib618 - fib786))
        take_profit = pending.get("take_profit")
        edge_bps = float(pending.get("expected_edge_bps") or 0.0)
        lev = min(float(unlocked_leverage), float(self.leverage), 3.0)
        is_maker = touched and not gapped
        self._live[symbol] = {
            "bars_open": 0,
            "opened_ts": now.isoformat(),
            "stop_distance": stop_dist,
            "entry": fib618,
            "side": side,
            "setup": self.name,
            "effective_stop": fib786,
            "take_profit": take_profit,
            "reached_1r": False,
            "swing_high": pending.get("swing_high"),
            "swing_low": pending.get("swing_low"),
            "original_size_usd": self.size_usd,
            "fill_kind": "maker" if is_maker else "taker_gap",
        }
        self._pending.pop(symbol, None)
        return [
            TradeIntent(
                symbol=symbol,
                side=side,
                action=IntentAction.OPEN,
                entry_price=fib618,
                stop_price=fib786,
                size_usd=self.size_usd,
                leverage=lev,
                take_profit=take_profit,
                is_maker=is_maker,
                limit_price=fib618,
                expected_edge_bps=edge_bps,
                meta={
                    "setup": self.name,
                    "urgency": "normal" if is_maker else "gap_through",
                    "fib618": fib618,
                    "fib786": fib786,
                    "stop_distance": stop_dist,
                    "swing_high": pending.get("swing_high"),
                    "swing_low": pending.get("swing_low"),
                    "hybrid_add": False,
                    "risk_pct": self.risk_pct,
                    "tf": "5m",
                    "fill_kind": "maker" if is_maker else "taker_gap",
                },
            )
        ]

    def _manage_open(
        self,
        *,
        symbol: str,
        book: OrderBookSnapshot,
        position: Position,
        bar: Candle,
        now: datetime,
    ) -> list[TradeIntent]:
        live = self._live.setdefault(
            symbol,
            {
                "bars_open": 0,
                "opened_ts": now.isoformat(),
                "stop_distance": abs(position.avg_entry - position.effective_stop),
                "entry": position.avg_entry,
                "side": position.side,
                "setup": self.name,
                "effective_stop": position.effective_stop,
                "take_profit": None,
                "reached_1r": False,
                "original_size_usd": position.avg_entry * position.total_size,
            },
        )
        live["bars_open"] = int(live.get("bars_open", 0)) + 1
        entry = float(live.get("entry", position.avg_entry))
        stop_distance = float(
            live.get("stop_distance") or abs(entry - position.effective_stop) or 0.0
        )
        side = position.side
        mark = book.mid
        current_stop = float(live.get("effective_stop", position.effective_stop))
        take_profit = live.get("take_profit")
        if take_profit is None and stop_distance > 0:
            if side == Side.LONG:
                take_profit = entry + self.tp_r * stop_distance
            else:
                take_profit = entry - self.tp_r * stop_distance
            live["take_profit"] = take_profit

        if side == Side.LONG:
            fav = float(bar.high)
            adv = float(bar.low)
            r_fav = (fav - entry) / stop_distance if stop_distance > 0 else 0.0
        else:
            fav = float(bar.low)
            adv = float(bar.high)
            r_fav = (entry - fav) / stop_distance if stop_distance > 0 else 0.0
        r_now = 0.0
        if stop_distance > 0 and entry > 0:
            if side == Side.LONG:
                r_now = (mark - entry) / stop_distance
            else:
                r_now = (entry - mark) / stop_distance

        if r_fav >= BE_R:
            live["reached_1r"] = True
            be = be_plus_fees_stop(side, entry, self.taker_fee)
            current_stop = clamp_stop(side, be, current_stop)
            live["effective_stop"] = current_stop

        reason: Optional[str] = None
        force_taker = False
        if take_profit is not None:
            if (side == Side.LONG and fav >= float(take_profit)) or (
                side == Side.SHORT and fav <= float(take_profit)
            ):
                reason = "take_profit_2p5r"
        if reason is None:
            if (side == Side.LONG and adv <= current_stop) or (
                side == Side.SHORT and adv >= current_stop
            ):
                reason = "stop_hit"
                force_taker = True
        if reason is None:
            opened_ts = live.get("opened_ts")
            age_min = 0.0
            if opened_ts:
                try:
                    age_min = (now - datetime.fromisoformat(str(opened_ts))).total_seconds() / 60.0
                except ValueError:
                    age_min = 0.0
            if age_min >= self.time_stop_minutes or int(live["bars_open"]) >= self.time_stop_bars:
                reason = f"time_stop_{self.time_stop_minutes}m"

        if reason is None:
            return []

        return [
            TradeIntent(
                symbol=symbol,
                side=side,
                action=IntentAction.CLOSE,
                entry_price=mark,
                stop_price=current_stop,
                size_usd=mark * position.total_size,
                leverage=position.leverage,
                is_maker=not force_taker,
                expected_edge_bps=0.0,
                meta={
                    "reason": reason,
                    "setup": self.name,
                    "bars_open": live["bars_open"],
                    "r_now": r_now,
                    "effective_stop": current_stop,
                    "reached_1r": bool(live.get("reached_1r")),
                    "tf": "5m",
                    "force_taker": force_taker,
                },
            )
        ]


__all__ = [
    "H8bFib5m",
    "SWING_BARS_5M",
    "C_LOOKBACKS",
    "C_TIME_STOP_MINUTES",
    "C_MAX_ENTRIES_PER_DAY",
    "SESSION_START_HOUR_UTC",
    "SESSION_END_HOUR_UTC",
    "is_5m_bar_close",
    "in_london_ny_session",
    "swing_window_5m",
]
