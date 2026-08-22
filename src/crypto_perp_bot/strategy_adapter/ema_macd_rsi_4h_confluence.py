"""
ema_macd_rsi_4h_confluence — 4h EMA50/200 + MACD hist + RSI confluence.

LOCKED:
  BTC+ETH; 4h via resample_ohlcv(candles, 48); need history for EMA200.
  Long: EMA50>EMA200 AND MACD hist>0 AND RSI in [45,70]
  Short: EMA50<EMA200 AND MACD hist<0 AND RSI in [30,55]
  stop min(2×ATR14_4h, 1.5% price) beyond signal extreme
  target +2R; exit EMA cross against OR stop / −2R
  max 2 entries/UTC day; hybrid OFF; $1k / 2% / 3×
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
from crypto_perp_bot.strategy_adapter.donchian_4h_breakout import (
    BARS_5M_PER_4H,
    is_4h_bar_close,
)
from crypto_perp_bot.strategy_adapter.features import (
    atr_wilder,
    ema,
    ema_series,
    macd_histogram,
    rsi_wilder,
)

EMA_FAST = 50
EMA_SLOW = 200
ATR_PERIOD = 14
RSI_PERIOD = 14
RSI_LONG_LO, RSI_LONG_HI = 45.0, 70.0
RSI_SHORT_LO, RSI_SHORT_HI = 30.0, 55.0
STOP_ATR_MULT = 2.0
STOP_PCT_CAP = 0.015  # 1.5%
EXIT_R = 2.0
MAX_ENTRIES_PER_DAY = 2
LEVERAGE = 3.0
ROUND_TRIP_MAKER_BPS = 12.0
MIN_4H_BARS = EMA_SLOW + 2  # EMA200 seed + pad; ATR/MACD/RSI need far less


def _as_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def _utc_day(ts: datetime) -> date:
    return _as_utc(ts).date()


def resample_4h_group48(candles_5m: Sequence[Candle]) -> list[Candle]:
    """Resample 5m→4h with group=48, dropping leading incomplete prefix."""
    xs = list(candles_5m)
    if not xs:
        return []
    trim = len(xs) % BARS_5M_PER_4H
    chunk = xs[trim:] if trim else xs
    return resample_ohlcv(chunk, BARS_5M_PER_4H)


def stop_distance_px(atr: float, price: float) -> float:
    if atr <= 0 or price <= 0:
        return 0.0
    return min(STOP_ATR_MULT * float(atr), STOP_PCT_CAP * float(price))


def stop_beyond_extreme(side: Side, signal: Candle, atr: float) -> tuple[float, float]:
    """min(2×ATR, 1.5%) beyond signal extreme (long below low / short above high)."""
    dist = stop_distance_px(atr, float(signal.close))
    if dist <= 0:
        return 0.0, 0.0
    if side == Side.LONG:
        return float(signal.low) - dist, dist
    return float(signal.high) + dist, dist


def long_confluence(ema50: float, ema200: float, macd_hist: float, rsi: float) -> bool:
    return (
        ema50 > 0
        and ema200 > 0
        and ema50 > ema200
        and macd_hist > 0
        and RSI_LONG_LO <= float(rsi) <= RSI_LONG_HI
    )


def short_confluence(ema50: float, ema200: float, macd_hist: float, rsi: float) -> bool:
    return (
        ema50 > 0
        and ema200 > 0
        and ema50 < ema200
        and macd_hist < 0
        and RSI_SHORT_LO <= float(rsi) <= RSI_SHORT_HI
    )


def ema_cross_against(side: Side, ema50: float, ema200: float) -> bool:
    """EMA50 crossed back through EMA200 against the open side."""
    if ema50 <= 0 or ema200 <= 0:
        return False
    if side == Side.LONG:
        return ema50 < ema200
    return ema50 > ema200


def indicators_4h(bars_4h: Sequence[Candle]) -> Optional[dict[str, float]]:
    if len(bars_4h) < MIN_4H_BARS:
        return None
    closes = [float(c.close) for c in bars_4h]
    series50 = ema_series(closes, EMA_FAST)
    series200 = ema_series(closes, EMA_SLOW)
    e50 = float(series50[-1])
    e200 = float(series200[-1])
    if e50 <= 0 or e200 <= 0:
        return None
    hist = macd_histogram(closes)
    rsi = rsi_wilder(closes, RSI_PERIOD)
    atr = atr_wilder(bars_4h, ATR_PERIOD)
    if atr <= 0:
        return None
    return {
        "ema50": e50,
        "ema200": e200,
        "macd_hist": float(hist),
        "rsi": float(rsi),
        "atr": float(atr),
    }


class EmaMacdRsi4hConfluence(StrategyAdapter):
    """4h EMA/MACD/RSI confluence. Hybrid OFF. Risk 2% (harness)."""

    name = "ema_macd_rsi_4h_confluence"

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
        need_5m = BARS_5M_PER_4H * (EMA_SLOW + 2)
        if len(candles_5m) < need_5m:
            return []

        now = _as_utc(clock or book.ts or candles_5m[-1].ts)
        self._roll_day(_utc_day(now))
        bar_5m_ts = _as_utc(candles_5m[-1].ts)
        at_4h_close = is_4h_bar_close(bar_5m_ts)

        # Fast path: flat + not 4h close → nothing to do (skip heavy resample)
        flat = position is None or position.total_size <= 0
        if flat and not at_4h_close:
            self._live.pop(symbol, None)
            return []

        # Manage open without full 4h work unless checking EMA exit
        if not flat and not at_4h_close:
            return self._manage_open(
                symbol=symbol,
                book=book,
                position=position,
                bars_4h=[],
                at_4h_close=False,
                bar_5m_ts=bar_5m_ts,
            )

        bars_4h = resample_4h_group48(candles_5m)
        if len(bars_4h) < MIN_4H_BARS:
            return []

        if not flat:
            return self._manage_open(
                symbol=symbol,
                book=book,
                position=position,
                bars_4h=bars_4h,
                at_4h_close=at_4h_close,
                bar_5m_ts=bar_5m_ts,
            )

        self._live.pop(symbol, None)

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

        ind = indicators_4h(bars_4h)
        if ind is None:
            return []

        side: Optional[Side] = None
        if long_confluence(ind["ema50"], ind["ema200"], ind["macd_hist"], ind["rsi"]):
            side = Side.LONG
        elif short_confluence(ind["ema50"], ind["ema200"], ind["macd_hist"], ind["rsi"]):
            side = Side.SHORT
        if side is None:
            return []

        signal = bars_4h[-1]
        return self._build_open(
            symbol=symbol,
            side=side,
            mid=mid,
            atr=ind["atr"],
            signal=signal,
            ind=ind,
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
        ind: dict[str, float],
        unlocked_leverage: float,
        day: date,
    ) -> list[TradeIntent]:
        stop, _dist = stop_beyond_extreme(side, signal, atr)
        if mid <= 0 or stop == 0.0:
            return []
        entry_stop_dist = abs(mid - stop)
        if entry_stop_dist <= 0:
            return []
        if side == Side.LONG and stop >= mid:
            return []
        if side == Side.SHORT and stop <= mid:
            return []

        take_profit = (
            mid + self.exit_r * entry_stop_dist
            if side == Side.LONG
            else mid - self.exit_r * entry_stop_dist
        )
        target_move_bps = (self.exit_r * entry_stop_dist / mid) * 10_000.0
        expected_edge_bps = max(0.0, target_move_bps - self.round_trip_fee_bps)
        if expected_edge_bps <= 0:
            return []

        lev = min(float(unlocked_leverage), float(self.leverage), 3.0)
        meta = {
            "setup": self.name,
            "urgency": "normal",
            "atr_4h": atr,
            "ema50": ind["ema50"],
            "ema200": ind["ema200"],
            "macd_hist": ind["macd_hist"],
            "rsi": ind["rsi"],
            "stop_distance": entry_stop_dist,
            "signal_extreme": float(signal.low if side == Side.LONG else signal.high),
            "r_multiple_targets": [self.exit_r],
            "hybrid_add": False,
            "risk_pct": self.risk_pct,
            "tf": "4h",
        }
        self._live[symbol] = {
            "entry": mid,
            "side": side,
            "setup": self.name,
            "effective_stop": stop,
            "stop_distance": entry_stop_dist,
            "take_profit": take_profit,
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
                "take_profit": None,
                "atr_4h": 0.0,
                "original_size_usd": position.avg_entry * position.total_size,
            },
        )
        side = position.side
        mark = book.mid
        current_stop = float(live.get("effective_stop", position.effective_stop))
        entry = float(live.get("entry", position.avg_entry))
        stop_distance = float(
            live.get("stop_distance") or abs(entry - current_stop) or 0.0
        )
        take_profit = live.get("take_profit")
        if take_profit is None and stop_distance > 0:
            take_profit = (
                entry + self.exit_r * stop_distance
                if side == Side.LONG
                else entry - self.exit_r * stop_distance
            )
            live["take_profit"] = take_profit

        r_now = 0.0
        if stop_distance > 0 and entry > 0:
            if side == Side.LONG:
                r_now = (mark - entry) / stop_distance
            else:
                r_now = (entry - mark) / stop_distance

        reason: Optional[str] = None

        # Disaster stop every 5m
        if (side == Side.LONG and mark <= current_stop) or (
            side == Side.SHORT and mark >= current_stop
        ):
            reason = "stop_hit"

        # −2R adverse (beyond stop safety)
        if reason is None and r_now <= -self.exit_r:
            reason = "stop_2r"

        # +2R target every 5m
        if reason is None and take_profit is not None:
            if (side == Side.LONG and mark >= float(take_profit)) or (
                side == Side.SHORT and mark <= float(take_profit)
            ):
                reason = "take_profit_2r"

        # EMA cross against on 4h close only
        if reason is None and at_4h_close:
            closes = [float(c.close) for c in bars_4h]
            e50 = ema(closes, EMA_FAST)
            e200 = ema(closes, EMA_SLOW)
            if ema_cross_against(side, e50, e200):
                reason = "ema_cross_against"

        if reason is None:
            return []

        if reason in ("stop_hit", "stop_2r"):
            block_ts = bar_5m_ts
            if not at_4h_close:
                u = _as_utc(bar_5m_ts)
                close_hour = (u.hour // 4) * 4 + 3
                block_ts = u.replace(hour=close_hour, minute=55, second=0, microsecond=0)
            self._no_reentry_ts[symbol] = block_ts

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
