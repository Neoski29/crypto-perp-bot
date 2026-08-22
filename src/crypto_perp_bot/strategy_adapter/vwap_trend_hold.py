"""
vwap_trend_hold — 15m EMA50 + session VWAP trend, 5m VWAP pullback entry.

LOCKED (Q3):
  BTC+ETH; long only if 15m close>EMA50 AND price>session VWAP (00:00 UTC);
  entry 5m pullback within 10bps of VWAP then close back above + vol≥1.2×SMA20
  (short mirror). Stop min(1×ATR14, 0.7%) beyond signal extreme; BE@1R;
  exit +2R or close<VWAP (short: close>VWAP). Max 3/UTC day; hybrid OFF;
  $1k / 2% / 3×.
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
from crypto_perp_bot.strategy_adapter.features import (
    atr_wilder,
    ema_series,
    session_vwap_series,
    sma,
)
from crypto_perp_bot.strategy_adapter.vwap_funding import (
    be_plus_fees_stop,
    clamp_stop,
)

EMA_TREND_PERIOD = 50
MIN_15M_BARS = 60
VOL_MA_PERIOD = 20
VOL_MULT = 1.2
VWAP_BPS = 10.0  # 10 bps = 0.10%
VWAP_TOL = VWAP_BPS / 10_000.0  # 0.001
STOP_ATR_MULT = 1.0
STOP_PCT_CAP = 0.007  # 0.7%
EXIT_R = 2.0
MAX_ENTRIES_PER_DAY = 3
LEVERAGE = 3.0
ROUND_TRIP_TAKER_BPS = 16.0
MIN_5M_BARS = max(VOL_MA_PERIOD + 2, 22)


def _as_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def _utc_day(ts: datetime) -> date:
    return _as_utc(ts).date()


def stop_distance_px(atr: float, price: float) -> float:
    if atr <= 0 or price <= 0:
        return 0.0
    return min(STOP_ATR_MULT * float(atr), STOP_PCT_CAP * float(price))


def vol_ok(cur_vol: float, vol_sma: float, mult: float = VOL_MULT) -> bool:
    return vol_sma > 0 and float(cur_vol) >= mult * float(vol_sma)


def within_10bps(px: float, vwap: float, tol: float = VWAP_TOL) -> bool:
    if vwap <= 0:
        return False
    return abs(float(px) - float(vwap)) / float(vwap) <= tol


def long_pullback_vwap(signal: Candle, vwap: float, tol: float = VWAP_TOL) -> bool:
    """5m: pullback within 10bps of VWAP then close back above."""
    if vwap <= 0:
        return False
    touched = float(signal.low) <= float(vwap) * (1.0 + tol)
    near = within_10bps(signal.low, vwap, tol) or float(signal.low) <= float(vwap)
    return touched and near and float(signal.close) > float(vwap)


def short_pullback_vwap(signal: Candle, vwap: float, tol: float = VWAP_TOL) -> bool:
    """Short mirror: high within 10bps of VWAP then close back below."""
    if vwap <= 0:
        return False
    touched = float(signal.high) >= float(vwap) * (1.0 - tol)
    near = within_10bps(signal.high, vwap, tol) or float(signal.high) >= float(vwap)
    return touched and near and float(signal.close) < float(vwap)


def stop_beyond_extreme(side: Side, signal: Candle, atr: float) -> tuple[float, float]:
    dist = stop_distance_px(atr, float(signal.close))
    if dist <= 0:
        return 0.0, 0.0
    if side == Side.LONG:
        stop = float(signal.low) - dist
    else:
        stop = float(signal.high) + dist
    return stop, dist


class VwapTrendHold(StrategyAdapter):
    """15m EMA50+VWAP trend, 5m VWAP pullback. Hybrid OFF. Risk 2%."""

    name = "vwap_trend_hold"

    def __init__(
        self,
        *,
        vol_mult: float = VOL_MULT,
        vwap_tol: float = VWAP_TOL,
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
        self.vwap_tol = float(vwap_tol)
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
        candles_15m: Optional[Sequence[Candle]] = None,
        **_: Any,
    ) -> list[TradeIntent]:
        _ = candles_15m
        candles_5m = list(candles)
        need_5m = max(MIN_5M_BARS, MIN_15M_BARS * 3 + 3)
        if len(candles_5m) < need_5m:
            return []

        now = _as_utc(clock or book.ts or candles_5m[-1].ts)
        self._roll_day(_utc_day(now))
        bar_ts = _as_utc(candles_5m[-1].ts)

        vwaps = session_vwap_series(candles_5m)
        vwap_now = float(vwaps[-1]) if vwaps else 0.0

        if position is not None and position.total_size > 0:
            return self._manage_open(
                symbol=symbol,
                book=book,
                position=position,
                bar_ts=bar_ts,
                vwap=vwap_now,
                signal_close=float(candles_5m[-1].close),
            )

        self._live.pop(symbol, None)

        blocked = self._no_reentry_ts.get(symbol)
        if blocked is not None and int(blocked.timestamp()) == int(bar_ts.timestamp()):
            return []

        if book.spread_bps > self.max_spread_bps:
            return []
        mid = book.mid
        if mid <= 0 or vwap_now <= 0:
            return []
        if self._entries_today >= self.max_entries_per_day:
            return []

        bars_15m = resample_ohlcv(candles_5m, 3)
        if len(bars_15m) < MIN_15M_BARS:
            return []
        closes_15 = [float(c.close) for c in bars_15m]
        ema50_s = ema_series(closes_15, EMA_TREND_PERIOD)
        ema50 = float(ema50_s[-1])
        close15 = float(closes_15[-1])
        if ema50 <= 0:
            return []

        bull = close15 > ema50 and mid > vwap_now
        bear = close15 < ema50 and mid < vwap_now
        if not bull and not bear:
            return []

        atr = atr_wilder(candles_5m, 14)
        if atr <= 0:
            return []
        signal = candles_5m[-1]
        vol_sma20 = sma([float(c.volume) for c in candles_5m], VOL_MA_PERIOD)
        if not vol_ok(signal.volume, vol_sma20, self.vol_mult):
            return []

        side: Optional[Side] = None
        if bull and long_pullback_vwap(signal, vwap_now, self.vwap_tol):
            side = Side.LONG
        elif bear and short_pullback_vwap(signal, vwap_now, self.vwap_tol):
            side = Side.SHORT
        if side is None:
            return []

        return self._build_open(
            symbol=symbol,
            side=side,
            mid=mid,
            atr=atr,
            signal=signal,
            vwap=vwap_now,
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
        signal: Candle,
        vwap: float,
        unlocked_leverage: float,
        day: date,
    ) -> list[TradeIntent]:
        stop, stop_dist_ext = stop_beyond_extreme(side, signal, atr)
        if stop_dist_ext <= 0 or mid <= 0:
            return []
        entry_stop_dist = abs(mid - stop)
        if entry_stop_dist <= 0:
            return []
        if side == Side.LONG and stop >= mid:
            return []
        if side == Side.SHORT and stop <= mid:
            return []

        if side == Side.LONG:
            take_profit = mid + self.exit_r * entry_stop_dist
        else:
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
            "hybrid_add": False,
            "risk_pct": self.risk_pct,
        }
        self._live[symbol] = {
            "bars_open": 0,
            "entry": mid,
            "side": side,
            "setup": self.name,
            "effective_stop": stop,
            "stop_distance": entry_stop_dist,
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
        vwap: float,
        signal_close: float,
    ) -> list[TradeIntent]:
        live = self._live.setdefault(
            symbol,
            {
                "bars_open": 0,
                "entry": position.avg_entry,
                "side": position.side,
                "setup": self.name,
                "effective_stop": position.effective_stop,
                "stop_distance": abs(position.avg_entry - position.effective_stop),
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

        # VWAP loss of trend: close back through VWAP
        if reason is None and vwap > 0:
            if side == Side.LONG and float(signal_close) < float(vwap):
                reason = "vwap_exit"
            elif side == Side.SHORT and float(signal_close) > float(vwap):
                reason = "vwap_exit"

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
                    "vwap": vwap,
                },
            )
        ]


__all__ = [
    "VwapTrendHold",
    "long_pullback_vwap",
    "short_pullback_vwap",
    "stop_distance_px",
    "within_10bps",
]
