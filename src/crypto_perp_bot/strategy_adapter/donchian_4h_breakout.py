"""
donchian_4h_breakout — classic Donchian channel breakout on 4h.

Exact one-shot (Pedro override risk 2%):
  Universe BTC+ETH. TF 4h (resample wall-clock UTC from 5m OKX cache).
  Equity $1k, risk 2% equity, fixed 3×, hybrid OFF, max 2 new entries/day,
  daily −3% kill ON. Fees 0.06/0.08. OKX labeled OK.
  Long: 4h close > highest high of prior 20 (exclude current).
  Short: close < lowest low of prior 20.
  Exit long: close < lowest low of prior 10. Exit short: close > highest high of prior 10.
  Hard stop (sizing/disaster only): min(2×ATR(14), 1.5% price) beyond entry — do NOT trail.
  Channel exit is primary. No same-bar re-entry after stop. Max 1 position (harness).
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
from crypto_perp_bot.strategy_adapter.features import atr_wilder

# Spec constants (locked — do not widen)
ENTRY_LOOKBACK = 20
EXIT_LOOKBACK = 10
ATR_PERIOD = 14
STOP_ATR_MULT = 2.0
STOP_PCT_CAP = 0.015  # 1.5%
MAX_ENTRIES_PER_DAY = 2
LEVERAGE = 3.0
BARS_5M_PER_4H = 48  # 4h / 5m
ROUND_TRIP_MAKER_BPS = 12.0
MIN_4H_BARS = ENTRY_LOOKBACK + ATR_PERIOD + 2


def _as_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def _utc_day(ts: datetime) -> date:
    return _as_utc(ts).date()


def floor_4h_utc(ts: datetime) -> datetime:
    """UTC wall-clock 4h bucket start (00/04/08/12/16/20)."""
    u = _as_utc(ts)
    return u.replace(hour=(u.hour // 4) * 4, minute=0, second=0, microsecond=0)


def is_4h_bar_close(ts: datetime) -> bool:
    """
    True when this 5m open-time stamp is the last bar of a UTC 4h bucket.
    OKX/MEXC 5m ts = bar open → last open in [H, H+4h) is hour%4==3, minute==55.
    """
    u = _as_utc(ts)
    return (u.hour % 4) == 3 and u.minute == 55


def resample_4h_utc(candles_5m: Sequence[Candle]) -> list[Candle]:
    """
    Wall-clock UTC 4h OHLCV from 5m open-time candles.
    Incomplete buckets (≠48 five-minute bars) are dropped.
    """
    if not candles_5m:
        return []
    buckets: dict[datetime, list[Candle]] = {}
    order: list[datetime] = []
    for c in candles_5m:
        key = floor_4h_utc(c.ts)
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        buckets[key].append(c)
    out: list[Candle] = []
    for key in order:
        part = buckets[key]
        if len(part) < BARS_5M_PER_4H:
            continue
        # Prefer exact bucket; if denser, take last 48 of the bucket
        part = part[-BARS_5M_PER_4H:]
        out.append(
            Candle(
                symbol=part[0].symbol,
                ts=part[-1].ts,  # close stamp = last 5m open (xx:55)
                open=float(part[0].open),
                high=max(float(c.high) for c in part),
                low=min(float(c.low) for c in part),
                close=float(part[-1].close),
                volume=sum(float(c.volume) for c in part),
            )
        )
    return out


def donchian_high(bars: Sequence[Candle], n: int) -> float:
    window = list(bars)[-n:]
    if len(window) < n:
        return float("nan")
    return max(float(c.high) for c in window)


def donchian_low(bars: Sequence[Candle], n: int) -> float:
    window = list(bars)[-n:]
    if len(window) < n:
        return float("nan")
    return min(float(c.low) for c in window)


def stop_distance_px(atr: float, price: float) -> float:
    """min(2×ATR, 1.5% of price)."""
    if atr <= 0 or price <= 0:
        return 0.0
    return min(STOP_ATR_MULT * float(atr), STOP_PCT_CAP * float(price))


def hard_stop_price(side: Side, entry: float, atr: float) -> tuple[float, float]:
    """Hard stop beyond entry. Returns (stop_price, stop_distance)."""
    dist = stop_distance_px(atr, entry)
    if dist <= 0 or entry <= 0:
        return 0.0, 0.0
    if side == Side.LONG:
        return float(entry) - dist, dist
    return float(entry) + dist, dist


def long_entry(close: float, prior_high_20: float) -> bool:
    return close > prior_high_20


def short_entry(close: float, prior_low_20: float) -> bool:
    return close < prior_low_20


def long_channel_exit(close: float, prior_low_10: float) -> bool:
    return close < prior_low_10


def short_channel_exit(close: float, prior_high_10: float) -> bool:
    return close > prior_high_10


class Donchian4hBreakout(StrategyAdapter):
    """4h Donchian breakout. Hybrid adds OFF. Hard stop fixed (no trail)."""

    name = "donchian_4h_breakout"

    def __init__(
        self,
        *,
        entry_lookback: int = ENTRY_LOOKBACK,
        exit_lookback: int = EXIT_LOOKBACK,
        atr_period: int = ATR_PERIOD,
        stop_atr_mult: float = STOP_ATR_MULT,
        stop_pct_cap: float = STOP_PCT_CAP,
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
        self.entry_lookback = int(entry_lookback)
        self.exit_lookback = int(exit_lookback)
        self.atr_period = int(atr_period)
        self.stop_atr_mult = float(stop_atr_mult)
        self.stop_pct_cap = float(stop_pct_cap)
        self.max_entries_per_day = int(max_entries_per_day)
        self.size_usd = float(size_usd)
        self.leverage = float(leverage)
        self.max_spread_bps = float(max_spread_bps)
        self.taker_fee = float(taker_fee)
        self.maker_fee = float(maker_fee)
        self.round_trip_fee_bps = float(round_trip_fee_bps)
        self.allow_hybrid_add = bool(allow_hybrid_add)  # always treated as OFF
        self.risk_pct = float(risk_pct)  # Pedro override — informational; harness sizes
        self._live: dict[str, dict[str, Any]] = {}
        self._entries_today = 0
        self._entries_day: Optional[date] = None
        # No same-bar re-entry after hard stop: symbol → 4h close ts when stop fired
        self._no_reentry_ts: dict[str, datetime] = {}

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
        if len(candles_5m) < BARS_5M_PER_4H * (self.entry_lookback + 2):
            return []

        now = _as_utc(clock or book.ts or candles_5m[-1].ts)
        self._roll_day(_utc_day(now))
        bar_5m_ts = _as_utc(candles_5m[-1].ts)
        at_4h_close = is_4h_bar_close(bar_5m_ts)

        bars_4h = resample_4h_utc(candles_5m)
        if len(bars_4h) < MIN_4H_BARS:
            return []

        if position is not None and position.total_size > 0:
            return self._manage_open(
                symbol=symbol,
                book=book,
                position=position,
                bars_4h=bars_4h,
                at_4h_close=at_4h_close,
                bar_5m_ts=bar_5m_ts,
            )

        self._live.pop(symbol, None)

        # Entries only on completed 4h close
        if not at_4h_close:
            return []

        # No same-bar re-entry after hard stop on this 4h bar
        blocked = self._no_reentry_ts.get(symbol)
        if blocked is not None and int(blocked.timestamp()) == int(bar_5m_ts.timestamp()):
            return []

        if book.spread_bps > self.max_spread_bps:
            return []
        mid = book.mid
        if mid <= 0:
            return []
        if self._entries_today >= self.max_entries_per_day:
            return []

        prior = bars_4h[:-1]
        cur = bars_4h[-1]
        if len(prior) < self.entry_lookback:
            return []
        hh20 = donchian_high(prior, self.entry_lookback)
        ll20 = donchian_low(prior, self.entry_lookback)
        atr = atr_wilder(bars_4h, self.atr_period)
        if atr <= 0:
            return []

        side: Optional[Side] = None
        if long_entry(float(cur.close), hh20):
            side = Side.LONG
        elif short_entry(float(cur.close), ll20):
            side = Side.SHORT
        if side is None:
            return []

        return self._build_open(
            symbol=symbol,
            side=side,
            mid=mid,
            atr=atr,
            unlocked_leverage=unlocked_leverage,
            day=_utc_day(now),
            hh20=hh20,
            ll20=ll20,
        )

    def _roll_day(self, day: date) -> None:
        if self._entries_day != day:
            self._entries_day = day
            self._entries_today = 0

    def _build_open(
        self,
        *,
        symbol: str,
        side: Side,
        mid: float,
        atr: float,
        unlocked_leverage: float,
        day: date,
        hh20: float,
        ll20: float,
    ) -> list[TradeIntent]:
        stop, stop_dist = hard_stop_price(side, mid, atr)
        if stop_dist <= 0 or mid <= 0:
            return []
        if side == Side.LONG and stop >= mid:
            return []
        if side == Side.SHORT and stop <= mid:
            return []

        # Assumed edge ≈ 1×ATR move minus round-trip maker fees (no fixed TP)
        target_move_bps = (atr / mid) * 10_000.0
        expected_edge_bps = max(0.0, target_move_bps - self.round_trip_fee_bps)
        if expected_edge_bps <= 0:
            return []

        lev = min(float(unlocked_leverage), float(self.leverage), 3.0)
        meta = {
            "setup": self.name,
            "urgency": "normal",
            "atr_4h": atr,
            "stop_distance": stop_dist,
            "donchian_high_20": hh20,
            "donchian_low_20": ll20,
            "hybrid_add": False,
            "risk_pct": self.risk_pct,
            "tf": "4h",
        }
        self._live[symbol] = {
            "entry": mid,
            "side": side,
            "setup": self.name,
            "effective_stop": stop,
            "stop_distance": stop_dist,
            "atr_4h": atr,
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
                take_profit=None,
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
        bars_4h: Sequence[Candle],
        at_4h_close: bool,
        bar_5m_ts: datetime,
    ) -> list[TradeIntent]:
        live = self._live.setdefault(
            symbol,
            {
                "entry": position.avg_entry,
                "side": position.side,
                "setup": self.name,
                "effective_stop": position.effective_stop,
                "stop_distance": abs(position.avg_entry - position.effective_stop),
                "atr_4h": 0.0,
                "original_size_usd": position.avg_entry * position.total_size,
            },
        )
        side = position.side
        mark = book.mid
        # Hard stop is fixed at entry — never trail / never widen
        current_stop = float(live.get("effective_stop", position.effective_stop))
        entry = float(live.get("entry", position.avg_entry))
        stop_distance = float(
            live.get("stop_distance") or abs(entry - current_stop) or 0.0
        )

        reason: Optional[str] = None

        # Disaster hard stop — check every 5m on mark
        if (side == Side.LONG and mark <= current_stop) or (
            side == Side.SHORT and mark >= current_stop
        ):
            reason = "stop_hit"

        # Primary: channel exit on 4h close only
        if reason is None and at_4h_close and len(bars_4h) >= self.exit_lookback + 1:
            prior = bars_4h[:-1]
            cur = bars_4h[-1]
            if len(prior) >= self.exit_lookback:
                if side == Side.LONG:
                    ll10 = donchian_low(prior, self.exit_lookback)
                    if long_channel_exit(float(cur.close), ll10):
                        reason = "channel_exit"
                else:
                    hh10 = donchian_high(prior, self.exit_lookback)
                    if short_channel_exit(float(cur.close), hh10):
                        reason = "channel_exit"

        if reason is None:
            return []

        if reason == "stop_hit":
            # Block re-entry on this 4h close stamp (or current 5m if mid-bucket)
            block_ts = bar_5m_ts
            if not at_4h_close:
                # Hold block through the remainder of this 4h bucket's close
                # by tagging the upcoming 4h close open-time (hour%4==3, :55)
                u = _as_utc(bar_5m_ts)
                close_hour = (u.hour // 4) * 4 + 3
                block_ts = u.replace(hour=close_hour, minute=55, second=0, microsecond=0)
            self._no_reentry_ts[symbol] = block_ts

        r_now = 0.0
        if stop_distance > 0 and entry > 0:
            if side == Side.LONG:
                r_now = (mark - entry) / stop_distance
            else:
                r_now = (entry - mark) / stop_distance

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
                    "tf": "4h",
                },
            )
        ]
