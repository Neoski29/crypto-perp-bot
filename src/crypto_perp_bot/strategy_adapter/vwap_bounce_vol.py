"""
vwap_bounce_vol — session-VWAP bounce with volume confirmation.

Exact one-shot:
  Universe BTC+ETH, 5m, session VWAP 00:00 UTC (typical×volume)
  Equity $1k, 1% risk, fixed 3×, hybrid OFF, max 3 new entries/day, daily −3% kill
  vol_ma=SMA(vol,20); bounce bar vol≥1.5×vol_ma; close in top/bottom 30% of bar
  Long ALL: (1) prior low≤VWAP and prior close<VWAP
            (2) signal low≤VWAP×1.001 AND close>VWAP
            (3) vol≥1.5×vol_ma
            (4) close in upper 30% of signal range
            (5) skip ATR(14)/close < 0.15%
  Short mirror.
  Max 1 pos (harness). No same-bar re-entry after stop.
  Stop: min(1.0×ATR, 0.6% price) beyond signal extreme.
  +1R→BE+fees. Full exit +2R only. Time stop: flat after 24 bars if not +1R.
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
from crypto_perp_bot.strategy_adapter.features import (
    atr_wilder,
    session_vwap_series,
    sma,
)
from crypto_perp_bot.strategy_adapter.vwap_funding import (
    be_plus_fees_stop,
    clamp_stop,
)

# Spec constants (locked — do not widen)
VOL_MA_PERIOD = 20
VOL_MULT = 1.5
VWAP_TOUCH_TOL = 1.001  # signal low ≤ VWAP×1.001 (long)
CLOSE_RANGE_PCT = 0.30  # top/bottom 30% of signal bar
ATR_PCT_MIN = 0.0015  # 0.15%
STOP_ATR_MULT = 1.0
STOP_PCT_CAP = 0.006  # 0.6%
EXIT_R = 2.0
MAX_HOLD_BARS = 24
MAX_ENTRIES_PER_DAY = 3
LEVERAGE = 3.0
ROUND_TRIP_TAKER_BPS = 16.0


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
    """min(1.0×ATR, 0.6% of price)."""
    if atr <= 0 or price <= 0:
        return 0.0
    return min(STOP_ATR_MULT * float(atr), STOP_PCT_CAP * float(price))


def close_in_upper_30(bar: Candle) -> bool:
    """Close in upper 30% of bar range (long bounce direction)."""
    rng = float(bar.high) - float(bar.low)
    if rng <= 0:
        return False
    return (float(bar.close) - float(bar.low)) / rng >= (1.0 - CLOSE_RANGE_PCT)


def close_in_lower_30(bar: Candle) -> bool:
    """Close in lower 30% of bar range (short bounce direction)."""
    rng = float(bar.high) - float(bar.low)
    if rng <= 0:
        return False
    return (float(bar.high) - float(bar.close)) / rng >= (1.0 - CLOSE_RANGE_PCT)


def vol_ok(cur_vol: float, vol_sma: float, mult: float = VOL_MULT) -> bool:
    return vol_sma > 0 and float(cur_vol) >= mult * float(vol_sma)


def long_signal(
    prior: Candle,
    signal: Candle,
    prior_vwap: float,
    signal_vwap: float,
    *,
    vol_sma: float,
    atr: float,
    vol_mult: float = VOL_MULT,
    atr_min: float = ATR_PCT_MIN,
) -> bool:
    """
    Long ALL must hold:
      (1) prior low≤VWAP and prior close<VWAP
      (2) signal low≤VWAP×1.001 AND close>VWAP
      (3) vol≥1.5×vol_ma
      (4) close in upper 30% of signal range
      (5) skip if ATR/close < 0.15%
    """
    if not (prior.low <= prior_vwap and prior.close < prior_vwap):
        return False
    if not (signal.low <= signal_vwap * VWAP_TOUCH_TOL and signal.close > signal_vwap):
        return False
    if not vol_ok(signal.volume, vol_sma, vol_mult):
        return False
    if not close_in_upper_30(signal):
        return False
    if not atr_pct_ok(atr, signal.close, min_pct=atr_min):
        return False
    return True


def short_signal(
    prior: Candle,
    signal: Candle,
    prior_vwap: float,
    signal_vwap: float,
    *,
    vol_sma: float,
    atr: float,
    vol_mult: float = VOL_MULT,
    atr_min: float = ATR_PCT_MIN,
) -> bool:
    """Short mirror of long_signal."""
    if not (prior.high >= prior_vwap and prior.close > prior_vwap):
        return False
    if not (
        signal.high >= signal_vwap / VWAP_TOUCH_TOL and signal.close < signal_vwap
    ):
        return False
    if not vol_ok(signal.volume, vol_sma, vol_mult):
        return False
    if not close_in_lower_30(signal):
        return False
    if not atr_pct_ok(atr, signal.close, min_pct=atr_min):
        return False
    return True


def stop_beyond_extreme(side: Side, signal: Candle, atr: float) -> tuple[float, float]:
    """
    Stop = min(1×ATR, 0.6% price) beyond signal extreme.
    Returns (stop_price, stop_distance).
    Long: below signal.low; short: above signal.high.
    Ref price for 0.6% cap = signal.close.
    """
    dist = stop_distance_px(atr, float(signal.close))
    if dist <= 0:
        return 0.0, 0.0
    if side == Side.LONG:
        stop = float(signal.low) - dist
    else:
        stop = float(signal.high) + dist
    return stop, dist


class VwapBounceVol(StrategyAdapter):
    """UTC session VWAP bounce with volume spike. Hybrid adds OFF."""

    name = "vwap_bounce_vol"

    def __init__(
        self,
        *,
        vol_mult: float = VOL_MULT,
        atr_pct_min: float = ATR_PCT_MIN,
        stop_atr_mult: float = STOP_ATR_MULT,
        stop_pct_cap: float = STOP_PCT_CAP,
        exit_r: float = EXIT_R,
        max_hold_bars_5m: int = MAX_HOLD_BARS,
        max_entries_per_day: int = MAX_ENTRIES_PER_DAY,
        size_usd: float = 200.0,
        leverage: float = LEVERAGE,
        max_spread_bps: float = 3.0,
        taker_fee: float = 0.0008,
        maker_fee: float = 0.0006,
        round_trip_fee_bps: float = ROUND_TRIP_TAKER_BPS,
        allow_hybrid_add: bool = False,
    ) -> None:
        self.vol_mult = float(vol_mult)
        self.atr_pct_min = float(atr_pct_min)
        self.stop_atr_mult = float(stop_atr_mult)
        self.stop_pct_cap = float(stop_pct_cap)
        self.exit_r = float(exit_r)
        self.max_hold_bars_5m = int(max_hold_bars_5m)
        self.max_entries_per_day = int(max_entries_per_day)
        self.size_usd = float(size_usd)
        self.leverage = float(leverage)
        self.max_spread_bps = float(max_spread_bps)
        self.taker_fee = float(taker_fee)
        self.maker_fee = float(maker_fee)
        self.round_trip_fee_bps = float(round_trip_fee_bps)
        self.allow_hybrid_add = bool(allow_hybrid_add)  # always treated as OFF
        self._live: dict[str, dict[str, Any]] = {}
        self._entries_today = 0
        self._entries_day: Optional[date] = None
        # No same-bar re-entry after stop: symbol → bar ts when stop/exit fired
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
        if len(candles_5m) < max(VOL_MA_PERIOD + 2, 20):
            return []

        now = _as_utc(clock or book.ts or candles_5m[-1].ts)
        self._roll_day(_utc_day(now))
        bar_ts = _as_utc(candles_5m[-1].ts)

        if position is not None and position.total_size > 0:
            return self._manage_open(
                symbol=symbol, book=book, position=position, bar_ts=bar_ts
            )

        self._live.pop(symbol, None)

        # No same-bar re-entry after stop/exit on this symbol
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

        atr = atr_wilder(candles_5m, 14)
        vwap_series = session_vwap_series(candles_5m)
        prior_vwap = float(vwap_series[-2])
        signal_vwap = float(vwap_series[-1])
        prior = candles_5m[-2]
        signal = candles_5m[-1]
        vol_sma20 = sma([float(c.volume) for c in candles_5m], VOL_MA_PERIOD)

        side: Optional[Side] = None
        if long_signal(
            prior,
            signal,
            prior_vwap,
            signal_vwap,
            vol_sma=vol_sma20,
            atr=atr,
            vol_mult=self.vol_mult,
            atr_min=self.atr_pct_min,
        ):
            side = Side.LONG
        elif short_signal(
            prior,
            signal,
            prior_vwap,
            signal_vwap,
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
            vwap=signal_vwap,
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
        vwap: float,
        signal: Candle,
        unlocked_leverage: float,
        day: date,
    ) -> list[TradeIntent]:
        stop, stop_dist = stop_beyond_extreme(side, signal, atr)
        if stop_dist <= 0 or mid <= 0:
            return []
        # Entry at mid; R measured from entry to stop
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
            "vwap": vwap,
            "stop_distance": entry_stop_dist,
            "signal_extreme": float(signal.low if side == Side.LONG else signal.high),
            "max_hold_bars_5m": self.max_hold_bars_5m,
            "r_multiple_targets": [1.0, self.exit_r],
            "hybrid_add": False,
        }
        self._live[symbol] = {
            "bars_open": 0,
            "max_hold": self.max_hold_bars_5m,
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
                "max_hold": self.max_hold_bars_5m,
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
        max_hold = int(live.get("max_hold", self.max_hold_bars_5m))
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
        # Full exit +2R only (no partials)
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
        # Time stop: flat after 24 bars if not +1R
        if reason is None and live["bars_open"] >= max_hold and not live.get("reached_1r"):
            reason = "time_stop"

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
