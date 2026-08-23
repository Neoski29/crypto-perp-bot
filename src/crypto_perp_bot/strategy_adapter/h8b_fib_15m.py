"""
H8b — BTCUSDT 15m fib-hold maker reclaim (Trader one-pager).

15m signals from UTC-aligned closed 5m bars. Swing = last 48×15m BEFORE
the signal; LIMIT @ fib618 maker; stop fib786; TP +2.5R; BE+fees at +1R;
time-stop 90m. Hybrid OFF. Paper intents only — never places live orders.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Optional, Sequence, Tuple

from crypto_perp_bot.models import (
    Candle,
    IntentAction,
    OrderBookSnapshot,
    Position,
    Side,
    TradeIntent,
)
from crypto_perp_bot.strategy_adapter.base import StrategyAdapter
from crypto_perp_bot.strategy_adapter.vwap_funding import be_plus_fees_stop, clamp_stop

FIB_618 = 0.618
FIB_786 = 0.786
SWING_BARS_15M = 48
MIN_STOP_PCT = 0.004  # 0.4%
TP_R = 2.5
BE_R = 1.0
TIME_STOP_MINUTES = 90
TIME_STOP_5M_BARS = TIME_STOP_MINUTES // 5  # 18
MAX_ENTRIES_PER_DAY = 1
LEVERAGE = 3.0
MAX_SPREAD_BPS = 3.0
# ~0.14% RT fee floor (taker+taker + slip) — skip if 2.5R move is thinner
RT_FEE_FLOOR = 0.0014
H8B_MAKER_FEE = 0.0002
H8B_TAKER_FEE = 0.0006
SYMBOL = "BTCUSDT"


def _as_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def _utc_day(ts: datetime) -> date:
    return _as_utc(ts).date()


def is_15m_bar_close(ts: datetime) -> bool:
    """Last 5m open-time in a UTC 15m bucket (minute % 15 == 10)."""
    return (_as_utc(ts).minute % 15) == 10


def resample_utc_15m(candles_5m: Sequence[Candle]) -> list[Candle]:
    """UTC-aligned 15m bars from 5m opens. Incomplete buckets are dropped."""
    buckets: dict[int, list[Candle]] = {}
    for c in candles_5m:
        epoch = int(_as_utc(c.ts).timestamp())
        bucket = epoch - (epoch % 900)
        buckets.setdefault(bucket, []).append(c)
    out: list[Candle] = []
    for bucket in sorted(buckets):
        part = sorted(buckets[bucket], key=lambda x: x.ts)
        if len(part) < 3:
            continue
        out.append(
            Candle(
                symbol=part[0].symbol,
                ts=part[-1].ts,
                open=part[0].open,
                high=max(float(c.high) for c in part),
                low=min(float(c.low) for c in part),
                close=float(part[-1].close),
                volume=sum(float(c.volume) for c in part),
            )
        )
    return out


def swing_window(bars_15m: Sequence[Candle]) -> list[Candle]:
    """Last 48 closed 15m bars BEFORE the signal (signal = last bar)."""
    prior = list(bars_15m)[:-1]
    return prior[-SWING_BARS_15M:]


def swing_high_low(
    window: Sequence[Candle],
) -> Optional[Tuple[float, float, datetime, datetime]]:
    if len(window) < 2:
        return None
    hi_bar = max(window, key=lambda c: (float(c.high), _as_utc(c.ts)))
    lo_bar = min(window, key=lambda c: (float(c.low), -_as_utc(c.ts).timestamp()))
    hi = float(hi_bar.high)
    lo = float(lo_bar.low)
    if hi <= lo:
        return None
    if int(hi_bar.ts.timestamp()) == int(lo_bar.ts.timestamp()):
        return None
    return hi, lo, _as_utc(hi_bar.ts), _as_utc(lo_bar.ts)


def fib_entry_stop(
    swing_high: float, swing_low: float, side: Side
) -> Tuple[float, float]:
    """Trader H8b fib618 entry / fib786 stop. Do not invert."""
    rng = float(swing_high) - float(swing_low)
    if rng <= 0:
        return 0.0, 0.0
    if side == Side.LONG:
        entry = float(swing_high) - FIB_618 * rng
        stop = float(swing_high) - FIB_786 * rng
    else:
        entry = float(swing_low) + FIB_618 * rng
        stop = float(swing_low) + FIB_786 * rng
    return float(entry), float(stop)


def stop_too_tight(entry: float, stop: float, min_pct: float = MIN_STOP_PCT) -> bool:
    if entry <= 0:
        return True
    return abs(entry - stop) / entry < float(min_pct)


def edge_below_fee_floor(
    entry: float, stop: float, *, tp_r: float = TP_R, floor: float = RT_FEE_FLOOR
) -> bool:
    if entry <= 0:
        return True
    move = tp_r * abs(entry - stop) / entry
    return move < float(floor)


def long_reclaim(signal: Candle, fib618: float, fib786: float) -> bool:
    if float(signal.close) <= fib618:
        return False
    if float(signal.low) > fib618:
        return False
    if float(signal.close) <= fib786:
        return False
    return True


def short_reclaim(signal: Candle, fib618: float, fib786: float) -> bool:
    if float(signal.close) >= fib618:
        return False
    if float(signal.high) < fib618:
        return False
    if float(signal.close) >= fib786:
        return False
    return True


def limit_touched(bar: Candle, limit: float) -> bool:
    return float(bar.low) <= float(limit) <= float(bar.high)


def gap_through_limit(
    side: Side, limit: float, bar: Candle, prev_close: Optional[float]
) -> bool:
    if prev_close is None or prev_close <= 0:
        return False
    if side == Side.LONG:
        return float(prev_close) >= float(limit) and float(bar.open) < float(limit)
    return float(prev_close) <= float(limit) and float(bar.open) > float(limit)


def pending_invalidated(side: Side, fib786: float, bar: Candle) -> bool:
    if side == Side.LONG:
        return float(bar.low) <= float(fib786)
    return float(bar.high) >= float(fib786)


class H8bFib15m(StrategyAdapter):
    """BTCUSDT 15m fib-hold maker reclaim. Hybrid OFF. Risk 2% (paper session)."""

    name = "h8b_fib_15m"
    display_name = "H8b"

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
        fill_on_signal: bool = False,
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
        # Locked PASS harness filled maker at fib618 on the reclaim 15m
        # (bar already tagged 618). Later-bar re-touch is live-paper only.
        self.fill_on_signal = bool(fill_on_signal)
        self._live: dict[str, dict[str, Any]] = {}
        self._pending: dict[str, dict[str, Any]] = {}
        self._entries_today = 0
        self._entries_day: Optional[date] = None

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
            # Working limits do not survive the UTC day (max 1 entry / day).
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
        _ = candles_15m  # always resample UTC-aligned ourselves
        if symbol.upper().replace("_", "") != SYMBOL:
            return []
        candles_5m = list(candles)
        if len(candles_5m) < (SWING_BARS_15M + 1) * 3:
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

        if not is_15m_bar_close(bar_ts):
            return []
        if book.spread_bps > self.max_spread_bps:
            return []
        if self._entries_today >= self.max_entries_per_day:
            return []
        if symbol in self._pending:
            return []

        bars_15m = resample_utc_15m(candles_5m)
        if len(bars_15m) < SWING_BARS_15M + 1:
            return []
        signal = bars_15m[-1]
        if int(_as_utc(signal.ts).timestamp()) != int(bar_ts.timestamp()):
            return []

        window = swing_window(bars_15m)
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
        if self.fill_on_signal:
            return self._maybe_fill_pending(
                symbol=symbol,
                bar=bar,
                prev_close=prev_close,
                now=now,
                book=book,
                unlocked_leverage=unlocked_leverage,
            )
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
        same_signal = False
        if sig_ts is not None:
            age_min = (now - _as_utc(sig_ts)).total_seconds() / 60.0
            if age_min >= self.time_stop_minutes:
                self._pending.pop(symbol, None)
                return []
            # Live-paper: wait for a later 5m (no same-bar lookahead).
            # Locked PASS harness: fill maker on this signal 15m (already tagged 618).
            same_signal = int(_as_utc(bar.ts).timestamp()) == int(_as_utc(sig_ts).timestamp())
            if same_signal and not self.fill_on_signal:
                return []

        # Signal 15m may wick through fib786 and still reclaim; do not cancel that bar.
        if not (self.fill_on_signal and same_signal) and pending_invalidated(side, fib786, bar):
            self._pending.pop(symbol, None)
            return []
        if book.spread_bps > self.max_spread_bps:
            return []

        gapped = gap_through_limit(side, fib618, bar, prev_close)
        touched = limit_touched(bar, fib618)
        if self.fill_on_signal and same_signal:
            gapped = False
            touched = True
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
                    "tf": "15m",
                    "fill_kind": "maker" if is_maker else "taker_gap",
                    "fill_on_signal": bool(self.fill_on_signal and same_signal),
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

        # Use bar extreme so +1R / TP / stop can print intra-bar after close.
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
            if age_min >= self.time_stop_minutes or int(live["bars_open"]) >= TIME_STOP_5M_BARS:
                reason = "time_stop_90m"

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
                    "tf": "15m",
                    "force_taker": force_taker,
                },
            )
        ]


__all__ = [
    "H8bFib15m",
    "FIB_618",
    "FIB_786",
    "MIN_STOP_PCT",
    "RT_FEE_FLOOR",
    "resample_utc_15m",
    "swing_window",
    "swing_high_low",
    "fib_entry_stop",
    "stop_too_tight",
    "edge_below_fee_floor",
    "long_reclaim",
    "short_reclaim",
    "is_15m_bar_close",
    "limit_touched",
    "gap_through_limit",
]
