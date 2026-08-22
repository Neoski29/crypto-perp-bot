"""
orb_utc_1h — Opening Range Breakout, first UTC hour.

LOCKED (Q2):
  BTC+ETH; Range = 00:00–01:00 UTC high/low from 5m bars.
  After 01:00: on 15m close, long if close>H / short if close<L.
  Stop: opposite range side, distance capped at min(1.5×ATR(14)_15m, 1% price).
  Target +2R or opposite-range break; flat by 23:00 UTC.
  Max 2 new entries/UTC day; hybrid OFF; $1k / 2% risk / 3× fixed.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Optional, Sequence, Tuple

from crypto_perp_bot.market_data.historical import resample_ohlcv
from crypto_perp_bot.models import (
    Candle,
    IntentAction,
    OrderBookSnapshot,
    Position,
    Side,
    TradeIntent,
)
from crypto_perp_bot.strategy_adapter.base import StrategyAdapter
from crypto_perp_bot.strategy_adapter.features import atr_wilder

RANGE_START_HOUR = 0
RANGE_END_HOUR = 1  # exclusive: bars with hour < 1
FLAT_HOUR = 23
ATR_PERIOD = 14
STOP_ATR_MULT = 1.5
STOP_PCT_CAP = 0.01  # 1%
EXIT_R = 2.0
MAX_ENTRIES_PER_DAY = 2
LEVERAGE = 3.0
ROUND_TRIP_MAKER_BPS = 12.0
MIN_15M_BARS = ATR_PERIOD + 2
MIN_5M_FOR_RANGE = 12  # 00:00..00:55


def _as_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def _utc_day(ts: datetime) -> date:
    return _as_utc(ts).date()


def is_15m_bar_close(ts: datetime) -> bool:
    """Last 5m open-time in a UTC 15m bucket (minute % 15 == 10)."""
    u = _as_utc(ts)
    return (u.minute % 15) == 10


def opening_range_hl(
    candles_5m: Sequence[Candle], day: date
) -> Optional[Tuple[float, float]]:
    """
    High/low of 5m bars whose UTC open is in [00:00, 01:00) on `day`.
    Needs a complete hour (12 bars) else None.
    """
    bars = [
        c
        for c in candles_5m
        if _utc_day(c.ts) == day and _as_utc(c.ts).hour < RANGE_END_HOUR
    ]
    if len(bars) < MIN_5M_FOR_RANGE:
        return None
    # Prefer exact 12 opens 00:00..00:55
    hour0 = [c for c in bars if _as_utc(c.ts).hour == RANGE_START_HOUR]
    if len(hour0) < MIN_5M_FOR_RANGE:
        return None
    hi = max(float(c.high) for c in hour0)
    lo = min(float(c.low) for c in hour0)
    if hi <= lo:
        return None
    return hi, lo


def stop_cap_distance(atr: float, price: float) -> float:
    """min(1.5×ATR, 1% price)."""
    if atr <= 0 or price <= 0:
        return 0.0
    return min(STOP_ATR_MULT * float(atr), STOP_PCT_CAP * float(price))


def orb_stop(
    side: Side, entry: float, range_h: float, range_l: float, atr: float
) -> Tuple[float, float]:
    """
    Stop at opposite range side, distance capped at min(1.5ATR, 1%).
    Long → toward L; short → toward H.
    Returns (stop_price, stop_distance).
    """
    cap = stop_cap_distance(atr, entry)
    if cap <= 0 or entry <= 0:
        return 0.0, 0.0
    if side == Side.LONG:
        natural = float(range_l)
        stop = max(natural, entry - cap)
        if stop >= entry:
            stop = entry - cap
    else:
        natural = float(range_h)
        stop = min(natural, entry + cap)
        if stop <= entry:
            stop = entry + cap
    dist = abs(entry - stop)
    return float(stop), float(dist)


class OrbUtc1h(StrategyAdapter):
    """UTC first-hour ORB on 15m closes. Hybrid OFF. Risk 2% (harness)."""

    name = "orb_utc_1h"

    def __init__(
        self,
        *,
        stop_atr_mult: float = STOP_ATR_MULT,
        stop_pct_cap: float = STOP_PCT_CAP,
        exit_r: float = EXIT_R,
        max_entries_per_day: int = MAX_ENTRIES_PER_DAY,
        size_usd: float = 200.0,
        leverage: float = LEVERAGE,
        max_spread_bps: float = 3.0,
        taker_fee: float = 0.0008,
        maker_fee: float = 0.0006,
        round_trip_fee_bps: float = ROUND_TRIP_MAKER_BPS,
        allow_hybrid_add: bool = False,
        risk_pct: float = 0.02,
    ) -> None:
        self.stop_atr_mult = float(stop_atr_mult)
        self.stop_pct_cap = float(stop_pct_cap)
        self.exit_r = float(exit_r)
        self.max_entries_per_day = int(max_entries_per_day)
        self.size_usd = float(size_usd)
        self.leverage = float(leverage)
        self.max_spread_bps = float(max_spread_bps)
        self.taker_fee = float(taker_fee)
        self.maker_fee = float(maker_fee)
        self.round_trip_fee_bps = float(round_trip_fee_bps)
        self.allow_hybrid_add = bool(allow_hybrid_add)
        self.risk_pct = float(risk_pct)
        self._live: dict[str, dict[str, Any]] = {}
        self._entries_today = 0
        self._entries_day: Optional[date] = None
        self._no_reentry_ts: dict[str, datetime] = {}
        self._range: dict[str, dict[str, Any]] = {}  # symbol -> {day,h,l}

    def on_bar(
        self,
        symbol: str,
        candles: Sequence[Candle],
        book: OrderBookSnapshot,
        *,
        position: Optional[Position] = None,
        unlocked_leverage: float = 3.0,
        clock: Optional[datetime] = None,
        **_: Any,
    ) -> list[TradeIntent]:
        candles_5m = list(candles)
        if len(candles_5m) < MIN_5M_FOR_RANGE + 3:
            return []

        now = _as_utc(clock or book.ts or candles_5m[-1].ts)
        day = _utc_day(now)
        self._roll_day(day)
        bar_ts = _as_utc(candles_5m[-1].ts)

        # Ensure today's range cached once available
        self._ensure_range(symbol, candles_5m, day)

        if position is not None and position.total_size > 0:
            return self._manage_open(
                symbol=symbol,
                book=book,
                position=position,
                bar_ts=bar_ts,
                now=now,
            )

        self._live.pop(symbol, None)

        # Flat window / no new entries at/after 23:00 UTC
        if now.hour >= FLAT_HOUR:
            return []
        # Range building — no entries before 01:00
        if now.hour < RANGE_END_HOUR:
            return []

        blocked = self._no_reentry_ts.get(symbol)
        if blocked is not None and int(blocked.timestamp()) == int(bar_ts.timestamp()):
            return []

        if not is_15m_bar_close(bar_ts):
            return []

        if book.spread_bps > self.max_spread_bps:
            return []
        mid = book.mid
        if mid <= 0:
            return []
        if self._entries_today >= self.max_entries_per_day:
            return []

        rng = self._range.get(symbol)
        if not rng or rng.get("day") != day:
            return []
        range_h = float(rng["h"])
        range_l = float(rng["l"])

        bars_15m = resample_ohlcv(candles_5m, 3)
        if len(bars_15m) < MIN_15M_BARS:
            return []
        cur15 = bars_15m[-1]
        close15 = float(cur15.close)
        atr = atr_wilder(bars_15m, ATR_PERIOD)
        if atr <= 0:
            return []

        side: Optional[Side] = None
        if close15 > range_h:
            side = Side.LONG
        elif close15 < range_l:
            side = Side.SHORT
        if side is None:
            return []

        return self._build_open(
            symbol=symbol,
            side=side,
            mid=mid,
            atr=atr,
            range_h=range_h,
            range_l=range_l,
            unlocked_leverage=unlocked_leverage,
            day=day,
        )

    def _roll_day(self, day: date) -> None:
        if self._entries_day != day:
            self._entries_day = day
            self._entries_today = 0

    def _ensure_range(
        self, symbol: str, candles_5m: Sequence[Candle], day: date
    ) -> None:
        cur = self._range.get(symbol)
        if cur and cur.get("day") == day:
            return
        hl = opening_range_hl(candles_5m, day)
        if hl is None:
            return
        self._range[symbol] = {"day": day, "h": hl[0], "l": hl[1]}

    def _build_open(
        self,
        *,
        symbol: str,
        side: Side,
        mid: float,
        atr: float,
        range_h: float,
        range_l: float,
        unlocked_leverage: float,
        day: date,
    ) -> list[TradeIntent]:
        stop, stop_dist = orb_stop(side, mid, range_h, range_l, atr)
        if stop_dist <= 0 or mid <= 0:
            return []
        if side == Side.LONG and stop >= mid:
            return []
        if side == Side.SHORT and stop <= mid:
            return []

        if side == Side.LONG:
            take_profit = mid + self.exit_r * stop_dist
        else:
            take_profit = mid - self.exit_r * stop_dist

        target_move_bps = (self.exit_r * stop_dist / mid) * 10_000.0
        expected_edge_bps = max(0.0, target_move_bps - self.round_trip_fee_bps)
        if expected_edge_bps <= 0:
            return []

        lev = min(float(unlocked_leverage), float(self.leverage), 3.0)
        meta = {
            "setup": self.name,
            "urgency": "normal",
            "atr_15m": atr,
            "range_high": range_h,
            "range_low": range_l,
            "stop_distance": stop_dist,
            "hybrid_add": False,
            "risk_pct": self.risk_pct,
            "tf": "15m",
        }
        self._live[symbol] = {
            "entry": mid,
            "side": side,
            "setup": self.name,
            "effective_stop": stop,
            "stop_distance": stop_dist,
            "take_profit": take_profit,
            "range_high": range_h,
            "range_low": range_l,
            "original_size_usd": self.size_usd,
        }
        self._entries_today += 1
        self._entries_day = day
        return [
            TradeIntent(
                symbol=symbol,
                side=side,
                action=IntentAction.OPEN,
                entry_price=mid,
                stop_price=stop,
                size_usd=self.size_usd,
                leverage=lev,
                take_profit=take_profit,
                is_maker=True,
                expected_edge_bps=expected_edge_bps,
                meta=meta,
            )
        ]

    def _manage_open(
        self,
        *,
        symbol: str,
        book: OrderBookSnapshot,
        position: Position,
        bar_ts: datetime,
        now: datetime,
    ) -> list[TradeIntent]:
        live = self._live.setdefault(
            symbol,
            {
                "entry": position.avg_entry,
                "side": position.side,
                "setup": self.name,
                "effective_stop": position.effective_stop,
                "stop_distance": abs(position.avg_entry - position.effective_stop),
                "take_profit": None,
                "range_high": None,
                "range_low": None,
                "original_size_usd": position.avg_entry * position.total_size,
            },
        )
        side = position.side
        mark = book.mid
        entry = float(live.get("entry", position.avg_entry))
        stop_distance = float(
            live.get("stop_distance") or abs(entry - position.effective_stop) or 0.0
        )
        current_stop = float(live.get("effective_stop", position.effective_stop))
        take_profit = live.get("take_profit")
        if take_profit is None and stop_distance > 0:
            if side == Side.LONG:
                take_profit = entry + self.exit_r * stop_distance
            else:
                take_profit = entry - self.exit_r * stop_distance
            live["take_profit"] = take_profit

        range_h = live.get("range_high")
        range_l = live.get("range_low")

        r_now = 0.0
        if stop_distance > 0 and entry > 0:
            if side == Side.LONG:
                r_now = (mark - entry) / stop_distance
            else:
                r_now = (entry - mark) / stop_distance

        reason: Optional[str] = None

        # Flat by 23:00 UTC
        if now.hour >= FLAT_HOUR:
            reason = "time_flat_2300"

        if reason is None and take_profit is not None:
            if (side == Side.LONG and mark >= float(take_profit)) or (
                side == Side.SHORT and mark <= float(take_profit)
            ):
                reason = "take_profit_2r"

        # Opposite range break
        if reason is None and range_h is not None and range_l is not None:
            if side == Side.LONG and mark <= float(range_l):
                reason = "opposite_break"
            elif side == Side.SHORT and mark >= float(range_h):
                reason = "opposite_break"

        if reason is None:
            if (side == Side.LONG and mark <= current_stop) or (
                side == Side.SHORT and mark >= current_stop
            ):
                reason = "stop_hit"

        if reason is None:
            return []

        if reason in ("stop_hit", "opposite_break"):
            self._no_reentry_ts[symbol] = bar_ts

        return [
            TradeIntent(
                symbol=symbol,
                side=side,
                action=IntentAction.CLOSE,
                entry_price=mark,
                stop_price=current_stop,
                size_usd=mark * position.total_size,
                leverage=position.leverage,
                is_maker=True,
                expected_edge_bps=0.0,
                meta={
                    "reason": reason,
                    "setup": self.name,
                    "r_now": r_now,
                    "effective_stop": current_stop,
                    "tf": "15m",
                },
            )
        ]


__all__ = [
    "OrbUtc1h",
    "opening_range_hl",
    "orb_stop",
    "stop_cap_distance",
    "is_15m_bar_close",
]
