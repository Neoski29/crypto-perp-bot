"""
htf_trend_pullback — 15m EMA50 trend + 5m EMA20 pullback entry.

Exact one-shot (LOCKED):
  Universe BTC+ETH; decide on 5m; trend = 15m EMA50 (resample 5m→15m yourself).
  Entry: 5m EMA20 touch+close in trend direction.
  vol ≥ 1.2×SMA20(5m); ATR% ≥ 0.15%; stop min(1×ATR14, 0.7% price) beyond signal extreme.
  BE+fees @ +1R; full exit +2R; max 3 entries/UTC day; hybrid OFF; $1k / 2% / 3×.
  CRITICAL: do NOT use feed candles_15m[-48:] for EMA50 — resample_ohlcv(candles, 3), need ≥60 15m bars.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Optional, Sequence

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
from crypto_perp_bot.strategy_adapter.features import atr_wilder, ema, ema_series, sma
from crypto_perp_bot.strategy_adapter.vwap_funding import (
    be_plus_fees_stop,
    clamp_stop,
)

# Spec constants (locked — do not widen)
EMA_TREND_PERIOD = 50  # 15m
EMA_ENTRY_PERIOD = 20  # 5m
MIN_15M_BARS = 60
VOL_MA_PERIOD = 20
VOL_MULT = 1.2
ATR_PCT_MIN = 0.0015  # 0.15%
STOP_ATR_MULT = 1.0
STOP_PCT_CAP = 0.007  # 0.7%
EXIT_R = 2.0
MAX_ENTRIES_PER_DAY = 3
LEVERAGE = 3.0
ROUND_TRIP_TAKER_BPS = 16.0
MIN_5M_BARS = max(VOL_MA_PERIOD + 2, EMA_ENTRY_PERIOD + 2, 22)


def _as_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def _utc_day(ts: datetime) -> date:
    return _as_utc(ts).date()


def atr_pct(atr: float, price: float) -> float:
    if price <= 0:
        return 0.0
    return float(atr) / float(price)


def atr_pct_ok(atr: float, price: float, min_pct: float = ATR_PCT_MIN) -> bool:
    return atr_pct(atr, price) >= min_pct


def stop_distance_px(atr: float, price: float) -> float:
    """min(1.0×ATR, 0.7% of price)."""
    if atr <= 0 or price <= 0:
        return 0.0
    return min(STOP_ATR_MULT * float(atr), STOP_PCT_CAP * float(price))


def vol_ok(cur_vol: float, vol_sma: float, mult: float = VOL_MULT) -> bool:
    return vol_sma > 0 and float(cur_vol) >= mult * float(vol_sma)


def trend_long_15m(close: float, ema50_now: float, ema50_prev: float) -> bool:
    """15m uptrend: close > EMA50 and EMA50 rising."""
    return (
        float(ema50_now) > 0
        and float(ema50_prev) > 0
        and float(close) > float(ema50_now)
        and float(ema50_now) > float(ema50_prev)
    )


def trend_short_15m(close: float, ema50_now: float, ema50_prev: float) -> bool:
    """15m downtrend: close < EMA50 and EMA50 falling."""
    return (
        float(ema50_now) > 0
        and float(ema50_prev) > 0
        and float(close) < float(ema50_now)
        and float(ema50_now) < float(ema50_prev)
    )


def long_pullback(prior: Candle, signal: Candle, ema20: float) -> bool:
    """
    5m EMA20 touch+close in long direction:
      (a) prior.low ≤ EMA20 ≤ signal.close, OR
      (b) signal.low ≤ EMA20 and signal.close > EMA20
    """
    e = float(ema20)
    if e <= 0:
        return False
    reclaim = float(prior.low) <= e <= float(signal.close)
    touch_close = float(signal.low) <= e and float(signal.close) > e
    return reclaim or touch_close


def short_pullback(prior: Candle, signal: Candle, ema20: float) -> bool:
    """Short mirror of long_pullback."""
    e = float(ema20)
    if e <= 0:
        return False
    reclaim = float(signal.close) <= e <= float(prior.high)
    touch_close = float(signal.high) >= e and float(signal.close) < e
    return reclaim or touch_close


def long_signal(
    prior: Candle,
    signal: Candle,
    ema20: float,
    *,
    trend_ok: bool,
    vol_sma: float,
    atr: float,
    vol_mult: float = VOL_MULT,
    atr_min: float = ATR_PCT_MIN,
) -> bool:
    if not trend_ok:
        return False
    if not long_pullback(prior, signal, ema20):
        return False
    if not vol_ok(signal.volume, vol_sma, vol_mult):
        return False
    if not atr_pct_ok(atr, signal.close, min_pct=atr_min):
        return False
    return True


def short_signal(
    prior: Candle,
    signal: Candle,
    ema20: float,
    *,
    trend_ok: bool,
    vol_sma: float,
    atr: float,
    vol_mult: float = VOL_MULT,
    atr_min: float = ATR_PCT_MIN,
) -> bool:
    if not trend_ok:
        return False
    if not short_pullback(prior, signal, ema20):
        return False
    if not vol_ok(signal.volume, vol_sma, vol_mult):
        return False
    if not atr_pct_ok(atr, signal.close, min_pct=atr_min):
        return False
    return True


def stop_beyond_extreme(side: Side, signal: Candle, atr: float) -> tuple[float, float]:
    """
    Stop = min(1×ATR, 0.7% price) beyond signal extreme.
    Long: below signal.low; short: above signal.high.
    """
    dist = stop_distance_px(atr, float(signal.close))
    if dist <= 0:
        return 0.0, 0.0
    if side == Side.LONG:
        stop = float(signal.low) - dist
    else:
        stop = float(signal.high) + dist
    return stop, dist


def _ema50_now_prev(bars_15m: Sequence[Candle]) -> tuple[float, float, float]:
    """Return (last_close, ema50_now, ema50_prev) or (0,0,0) if insufficient."""
    if len(bars_15m) < max(EMA_TREND_PERIOD + 1, MIN_15M_BARS):
        return 0.0, 0.0, 0.0
    closes = [float(c.close) for c in bars_15m]
    series = ema_series(closes, EMA_TREND_PERIOD)
    now = float(series[-1])
    prev = float(series[-2])
    if now <= 0 or prev <= 0:
        return 0.0, 0.0, 0.0
    return float(closes[-1]), now, prev


class HtfTrendPullback(StrategyAdapter):
    """15m EMA50 trend + 5m EMA20 pullback. Hybrid adds OFF. Risk 2% (harness)."""

    name = "htf_trend_pullback"

    def __init__(
        self,
        *,
        vol_mult: float = VOL_MULT,
        atr_pct_min: float = ATR_PCT_MIN,
        stop_atr_mult: float = STOP_ATR_MULT,
        stop_pct_cap: float = STOP_PCT_CAP,
        exit_r: float = EXIT_R,
        max_entries_per_day: int = MAX_ENTRIES_PER_DAY,
        size_usd: float = 200.0,
        leverage: float = LEVERAGE,
        max_spread_bps: float = 3.0,
        taker_fee: float = 0.0008,
        maker_fee: float = 0.0006,
        round_trip_fee_bps: float = ROUND_TRIP_TAKER_BPS,
        allow_hybrid_add: bool = False,
        risk_pct: float = 0.02,
    ) -> None:
        self.vol_mult = float(vol_mult)
        self.atr_pct_min = float(atr_pct_min)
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

    def on_bar(
        self,
        symbol: str,
        candles: Sequence[Candle],
        book: OrderBookSnapshot,
        *,
        position: Optional[Position] = None,
        unlocked_leverage: float = 3.0,
        clock: Optional[datetime] = None,
        candles_15m: Optional[Sequence[Candle]] = None,  # ignored — resample ourselves
        **_: Any,
    ) -> list[TradeIntent]:
        _ = candles_15m  # CRITICAL: never trust feed 15m slice for EMA50
        candles_5m = list(candles)
        need_5m = max(MIN_5M_BARS, MIN_15M_BARS * 3 + 3)
        if len(candles_5m) < need_5m:
            return []

        now = _as_utc(clock or book.ts or candles_5m[-1].ts)
        self._roll_day(_utc_day(now))
        bar_ts = _as_utc(candles_5m[-1].ts)

        if position is not None and position.total_size > 0:
            return self._manage_open(
                symbol=symbol, book=book, position=position, bar_ts=bar_ts
            )

        self._live.pop(symbol, None)

        blocked = self._no_reentry_ts.get(symbol)
        if blocked is not None and int(blocked.timestamp()) == int(bar_ts.timestamp()):
            return []

        if book.spread_bps > self.max_spread_bps:
            return []
        mid = book.mid
        if mid <= 0:
            return []
        if self._entries_today >= self.max_entries_per_day:
            return []

        bars_15m = resample_ohlcv(candles_5m, 3)
        if len(bars_15m) < MIN_15M_BARS:
            return []
        close15, ema50_now, ema50_prev = _ema50_now_prev(bars_15m)
        if ema50_now <= 0:
            return []
        bull = trend_long_15m(close15, ema50_now, ema50_prev)
        bear = trend_short_15m(close15, ema50_now, ema50_prev)
        if not bull and not bear:
            return []

        atr = atr_wilder(candles_5m, 14)
        closes_5m = [float(c.close) for c in candles_5m]
        ema20 = ema(closes_5m, EMA_ENTRY_PERIOD)
        if ema20 <= 0 or atr <= 0:
            return []
        prior = candles_5m[-2]
        signal = candles_5m[-1]
        vol_sma20 = sma([float(c.volume) for c in candles_5m], VOL_MA_PERIOD)

        side: Optional[Side] = None
        if bull and long_signal(
            prior,
            signal,
            ema20,
            trend_ok=True,
            vol_sma=vol_sma20,
            atr=atr,
            vol_mult=self.vol_mult,
            atr_min=self.atr_pct_min,
        ):
            side = Side.LONG
        elif bear and short_signal(
            prior,
            signal,
            ema20,
            trend_ok=True,
            vol_sma=vol_sma20,
            atr=atr,
            vol_mult=self.vol_mult,
            atr_min=self.atr_pct_min,
        ):
            side = Side.SHORT
        if side is None:
            return []

        return self._build_open(
            symbol=symbol,
            side=side,
            mid=mid,
            atr=atr,
            ema20=ema20,
            signal=signal,
            unlocked_leverage=unlocked_leverage,
            day=_utc_day(now),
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
        ema20: float,
        signal: Candle,
        unlocked_leverage: float,
        day: date,
    ) -> list[TradeIntent]:
        stop, stop_dist = stop_beyond_extreme(side, signal, atr)
        if stop_dist <= 0 or mid <= 0:
            return []
        entry_stop_dist = abs(mid - stop)
        if entry_stop_dist <= 0:
            return []
        if side == Side.LONG:
            if stop >= mid:
                return []
            take_profit = mid + self.exit_r * entry_stop_dist
        else:
            if stop <= mid:
                return []
            take_profit = mid - self.exit_r * entry_stop_dist

        target_move_bps = (self.exit_r * entry_stop_dist / mid) * 10_000.0
        expected_edge_bps = max(0.0, target_move_bps - self.round_trip_fee_bps)
        if expected_edge_bps <= 0:
            return []

        lev = min(float(unlocked_leverage), float(self.leverage), 3.0)
        meta = {
            "setup": self.name,
            "urgency": "normal",
            "atr_5m": atr,
            "ema20_5m": ema20,
            "stop_distance": entry_stop_dist,
            "signal_extreme": float(signal.low if side == Side.LONG else signal.high),
            "r_multiple_targets": [1.0, self.exit_r],
            "hybrid_add": False,
            "risk_pct": self.risk_pct,
        }
        self._live[symbol] = {
            "bars_open": 0,
            "stop_distance": entry_stop_dist,
            "entry": mid,
            "side": side,
            "setup": self.name,
            "effective_stop": stop,
            "take_profit": take_profit,
            "reached_1r": False,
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
    ) -> list[TradeIntent]:
        live = self._live.setdefault(
            symbol,
            {
                "bars_open": 0,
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
            live.get("stop_distance")
            or abs(position.avg_entry - position.effective_stop)
        )
        side = position.side
        mark = book.mid
        current_stop = float(live.get("effective_stop", position.effective_stop))
        take_profit = live.get("take_profit")
        if take_profit is None and stop_distance > 0:
            if side == Side.LONG:
                take_profit = entry + self.exit_r * stop_distance
            else:
                take_profit = entry - self.exit_r * stop_distance
            live["take_profit"] = take_profit

        r_now = 0.0
        if stop_distance > 0 and entry > 0:
            if side == Side.LONG:
                r_now = (mark - entry) / stop_distance
            else:
                r_now = (entry - mark) / stop_distance

        # +1R → BE+fees (never widen)
        if r_now >= 1.0:
            live["reached_1r"] = True
            be = be_plus_fees_stop(side, entry, self.taker_fee)
            current_stop = clamp_stop(side, be, current_stop)
            live["effective_stop"] = current_stop

        reason: Optional[str] = None
        if take_profit is not None:
            if (side == Side.LONG and mark >= float(take_profit)) or (
                side == Side.SHORT and mark <= float(take_profit)
            ):
                reason = "take_profit_2r"
        if reason is None:
            if (side == Side.LONG and mark <= current_stop) or (
                side == Side.SHORT and mark >= current_stop
            ):
                reason = "stop_hit"

        if reason is None:
            return []

        if reason == "stop_hit":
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
                    "bars_open": live["bars_open"],
                    "r_now": r_now,
                    "effective_stop": current_stop,
                    "reached_1r": bool(live.get("reached_1r")),
                },
            )
        ]
