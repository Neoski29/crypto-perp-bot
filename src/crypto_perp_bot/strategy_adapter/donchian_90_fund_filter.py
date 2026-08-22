"""
donchian_90_fund_filter — 4h Donchian 20/10 with funding filter.

LOCKED (Q1):
  BTC+ETH; 4h via resample_ohlcv(candles, 48); enough history for Donchian20.
  Long: close > prior HH20 AND funding_rate <= +0.0003 (+0.03%).
  Short: close < prior LL20 AND funding_rate >= -0.0003 (-0.03%).
  Hard stop (sizing/disaster only): min(2×ATR(14)_4h, 1.5% price) — do NOT trail.
  Exit: Donchian 10 channel break against. No same-bar re-entry after stop.
  Max 2 new entries/UTC day; hybrid OFF; $1k / 2% risk / 3× fixed.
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
    donchian_high,
    donchian_low,
    hard_stop_price,
    is_4h_bar_close,
    long_channel_exit,
    long_entry,
    short_channel_exit,
    short_entry,
    stop_distance_px,
)
from crypto_perp_bot.strategy_adapter.features import atr_wilder
from crypto_perp_bot.strategy_adapter.trend_funding_gate_4h import (
    funding_blocks_long,
    funding_blocks_short,
)

ENTRY_LOOKBACK = 20
EXIT_LOOKBACK = 10
ATR_PERIOD = 14
STOP_ATR_MULT = 2.0
STOP_PCT_CAP = 0.015  # 1.5%
MAX_ENTRIES_PER_DAY = 2
LEVERAGE = 3.0
FUNDING_LONG_MAX = 0.0003  # long only if funding <= +0.03%
FUNDING_SHORT_MIN = -0.0003  # short only if funding >= -0.03%
ROUND_TRIP_MAKER_BPS = 12.0
MIN_4H_BARS = ENTRY_LOOKBACK + ATR_PERIOD + 2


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


class Donchian90FundFilter(StrategyAdapter):
    """4h Donchian breakout with funding filter. Hybrid OFF. Hard stop fixed."""

    name = "donchian_90_fund_filter"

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
        funding_long_max: float = FUNDING_LONG_MAX,
        funding_short_min: float = FUNDING_SHORT_MIN,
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
        self.allow_hybrid_add = bool(allow_hybrid_add)
        self.risk_pct = float(risk_pct)
        self.funding_long_max = float(funding_long_max)
        self.funding_short_min = float(funding_short_min)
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
        if len(candles_5m) < BARS_5M_PER_4H * (self.entry_lookback + 2):
            return []

        now = _as_utc(clock or book.ts or candles_5m[-1].ts)
        self._roll_day(_utc_day(now))
        bar_5m_ts = _as_utc(candles_5m[-1].ts)
        at_4h_close = is_4h_bar_close(bar_5m_ts)

        bars_4h = resample_4h_group48(candles_5m)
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

        if not at_4h_close:
            return []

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

        funding = float(book.funding_rate)
        side: Optional[Side] = None
        if long_entry(float(cur.close), hh20):
            side = Side.LONG
        elif short_entry(float(cur.close), ll20):
            side = Side.SHORT
        if side is None:
            return []

        # Long only if funding <= +0.03%; short only if funding >= -0.03%
        if side == Side.LONG and funding_blocks_long(funding, self.funding_long_max):
            return []
        if side == Side.SHORT and funding_blocks_short(
            funding, self.funding_short_min
        ):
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
            funding=funding,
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
        funding: float,
    ) -> list[TradeIntent]:
        stop, stop_dist = hard_stop_price(side, mid, atr)
        if stop_dist <= 0 or mid <= 0:
            return []
        if side == Side.LONG and stop >= mid:
            return []
        if side == Side.SHORT and stop <= mid:
            return []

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
            "funding_rate": funding,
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
        current_stop = float(live.get("effective_stop", position.effective_stop))
        entry = float(live.get("entry", position.avg_entry))
        stop_distance = float(
            live.get("stop_distance") or abs(entry - current_stop) or 0.0
        )

        reason: Optional[str] = None

        if (side == Side.LONG and mark <= current_stop) or (
            side == Side.SHORT and mark >= current_stop
        ):
            reason = "stop_hit"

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
            block_ts = bar_5m_ts
            if not at_4h_close:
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


# re-export for tests
__all__ = [
    "Donchian90FundFilter",
    "resample_4h_group48",
    "stop_distance_px",
    "FUNDING_LONG_MAX",
    "FUNDING_SHORT_MIN",
]
