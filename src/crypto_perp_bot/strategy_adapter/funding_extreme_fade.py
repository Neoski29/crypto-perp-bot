"""
FundingExtremeFade (name=funding_extreme_fade) — fade crowded extremes.

Entry (5m close): extreme |funding| + stretch vs VWAP in funding's direction → fade.
Exit: ATR/pct stop, +1R→BE+fees, then 1.5×ATR trail; time-stop at next funding if never +1R.
Hybrid adds OFF. Paper intents only.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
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
    percentile,
    session_or_rolling_vwap,
)
from crypto_perp_bot.strategy_adapter.vwap_funding import (
    be_plus_fees_stop,
    clamp_stop,
)

# Spec constants
FUNDING_ABS_FLOOR = 0.0003
FUNDING_LOOKBACK = timedelta(days=30)
STRETCH_ATR_MULT = 1.5
ATR_PCT_MIN = 0.0015  # 0.15%
STOP_ATR_MULT = 1.0
STOP_PCT_CAP = 0.008  # 0.8%
TRAIL_ATR_MULT = 1.5
MAX_HOLD_BARS_5M = 96  # ~8h backup
MIN_PRIOR_FUNDING = 20
ROUND_TRIP_TAKER_BPS = 16.0


def _as_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def funding_abs_threshold(prior_abs_rates: Sequence[float], floor: float = FUNDING_ABS_FLOOR) -> float:
    """max(floor, 90th pct of |funding| over prior window)."""
    if not prior_abs_rates:
        return float("inf")
    return max(float(floor), percentile(prior_abs_rates, 90.0))


def is_funding_extreme(
    last_rate: float,
    prior_rates: Sequence[float],
    *,
    floor: float = FUNDING_ABS_FLOOR,
    min_prior: int = MIN_PRIOR_FUNDING,
) -> bool:
    """True when abs(last settled funding) ≥ max(floor, p90(|prior|))."""
    if len(prior_rates) < min_prior:
        return False
    thr = funding_abs_threshold([abs(float(r)) for r in prior_rates], floor=floor)
    return abs(float(last_rate)) >= thr


def prior_funding_rates(
    stamps: Sequence[Any],
    *,
    asof: datetime,
    lookback: timedelta = FUNDING_LOOKBACK,
) -> tuple[Optional[float], list[float]]:
    """
    Return (last_settled_rate, prior rates strictly before last settled within lookback).
    stamps: objects with .ts and .rate (FundingStamp) or (ts, rate) tuples.
    """
    asof = _as_utc(asof)
    parsed: list[tuple[datetime, float]] = []
    for s in stamps:
        if hasattr(s, "ts") and hasattr(s, "rate"):
            parsed.append((_as_utc(s.ts), float(s.rate)))
        else:
            ts, rate = s  # type: ignore[misc]
            parsed.append((_as_utc(ts), float(rate)))
    parsed.sort(key=lambda x: x[0])
    settled = [p for p in parsed if p[0] <= asof]
    if not settled:
        return None, []
    last_ts, last_rate = settled[-1]
    window_start = last_ts - lookback
    prior = [r for (t, r) in settled if window_start <= t < last_ts]
    return last_rate, prior


def stretch_direction(
    close: float,
    vwap: float,
    atr: float,
    funding_rate: float,
    *,
    stretch_mult: float = STRETCH_ATR_MULT,
) -> Optional[str]:
    """
    Crowded side when price is ≥ stretch_mult×ATR from VWAP in funding's direction.
    Returns 'long' (crowded long), 'short' (crowded short), or None.
    """
    if atr <= 0 or vwap <= 0:
        return None
    stretch = stretch_mult * atr
    if funding_rate > 0 and close >= vwap + stretch:
        return "long"
    if funding_rate < 0 and close <= vwap - stretch:
        return "short"
    return None


def fade_side_for_crowd(crowd: str) -> Side:
    """Fade: short crowded longs; long crowded shorts."""
    if crowd == "long":
        return Side.SHORT
    return Side.LONG


def atr_pct_ok(atr: float, price: float, min_pct: float = ATR_PCT_MIN) -> bool:
    if price <= 0:
        return False
    return (atr / price) >= min_pct


def stop_distance_px(atr: float, price: float) -> float:
    """min(1.0×ATR, 0.8% price)."""
    return min(STOP_ATR_MULT * atr, STOP_PCT_CAP * price)


def entry_signal(
    *,
    close: float,
    vwap: float,
    atr: float,
    last_funding: float,
    prior_funding: Sequence[float],
    funding_floor: float = FUNDING_ABS_FLOOR,
) -> Optional[Side]:
    """Pure entry predicate → fade side, or None."""
    if not atr_pct_ok(atr, close):
        return None
    if not is_funding_extreme(last_funding, prior_funding, floor=funding_floor):
        return None
    crowd = stretch_direction(close, vwap, atr, last_funding)
    if crowd is None:
        return None
    return fade_side_for_crowd(crowd)


def next_funding_ts(stamps: Sequence[Any], after: datetime) -> Optional[datetime]:
    after = _as_utc(after)
    best: Optional[datetime] = None
    for s in stamps:
        ts = _as_utc(s.ts) if hasattr(s, "ts") else _as_utc(s[0])
        if ts > after and (best is None or ts < best):
            best = ts
    return best


def manage_exit(
    *,
    side: Side,
    entry: float,
    stop_distance: float,
    atr_at_entry: float,
    mark: float,
    current_stop: float,
    reached_1r: bool,
    bars_open: int,
    clock: datetime,
    next_funding: Optional[datetime],
    taker_fee: float,
    max_hold_bars: int = MAX_HOLD_BARS_5M,
) -> tuple[Optional[str], float, bool]:
    """
    Exit / trail update.
    Returns (close_reason | None, new_effective_stop, reached_1r).
    """
    if stop_distance <= 0 or entry <= 0:
        return "invalid", current_stop, reached_1r

    if side == Side.LONG:
        r_now = (mark - entry) / stop_distance
    else:
        r_now = (entry - mark) / stop_distance

    hit_1r = reached_1r or r_now >= 1.0
    proposed = current_stop

    if hit_1r:
        be = be_plus_fees_stop(side, entry, taker_fee)
        proposed = clamp_stop(side, be, proposed)
        # Trail 1.5×ATR from mark after +1R
        trail_dist = TRAIL_ATR_MULT * atr_at_entry
        if side == Side.LONG:
            trail = mark - trail_dist
        else:
            trail = mark + trail_dist
        proposed = clamp_stop(side, trail, proposed)

    # Stop hit
    if (side == Side.LONG and mark <= proposed) or (
        side == Side.SHORT and mark >= proposed
    ):
        return "stop_hit", proposed, hit_1r

    # Time stop: next funding if never reached +1R (max ~8h)
    if not hit_1r:
        if next_funding is not None and _as_utc(clock) >= _as_utc(next_funding):
            return "time_stop_funding", proposed, hit_1r
        if bars_open >= max_hold_bars:
            return "time_stop_max_hold", proposed, hit_1r

    return None, proposed, hit_1r


class FundingExtremeFade(StrategyAdapter):
    """Fade funding extremes stretched vs VWAP. No hybrid adds."""

    name = "funding_extreme_fade"

    def __init__(
        self,
        *,
        funding_floor: float = FUNDING_ABS_FLOOR,
        stretch_atr_mult: float = STRETCH_ATR_MULT,
        atr_pct_min: float = ATR_PCT_MIN,
        size_usd: float = 200.0,
        leverage: float = 3.0,
        max_spread_bps: float = 3.0,
        taker_fee: float = 0.0008,
        round_trip_fee_bps: float = ROUND_TRIP_TAKER_BPS,
        allow_hybrid_add: bool = False,
    ) -> None:
        self.funding_floor = funding_floor
        self.stretch_atr_mult = stretch_atr_mult
        self.atr_pct_min = atr_pct_min
        self.size_usd = size_usd
        self.leverage = leverage
        self.max_spread_bps = max_spread_bps
        self.taker_fee = taker_fee
        self.round_trip_fee_bps = round_trip_fee_bps
        self.allow_hybrid_add = bool(allow_hybrid_add)
        self._live: dict[str, dict[str, Any]] = {}

    def on_bar(
        self,
        symbol: str,
        candles: Sequence[Candle],
        book: OrderBookSnapshot,
        *,
        open_interest: Optional[float] = None,
        oi_change_pct: Optional[float] = None,
        oi_prev: Optional[float] = None,
        candles_15m: Optional[Sequence[Candle]] = None,
        candles_1d: Optional[Sequence[Candle]] = None,
        price_change_1h: Optional[float] = None,
        position: Optional[Position] = None,
        unlocked_leverage: float = 3.0,
        funding_stamps: Optional[Sequence[Any]] = None,
        clock: Optional[datetime] = None,
        **_: Any,
    ) -> list[TradeIntent]:
        _ = (open_interest, oi_change_pct, oi_prev, candles_15m, candles_1d, price_change_1h)
        candles_5m = list(candles)
        if len(candles_5m) < 20:
            return []

        now = _as_utc(clock or book.ts or candles_5m[-1].ts)
        stamps = list(funding_stamps or [])

        if position is not None and position.total_size > 0:
            return self._manage_open(
                symbol=symbol,
                book=book,
                position=position,
                stamps=stamps,
                clock=now,
            )

        self._live.pop(symbol, None)

        if book.spread_bps > self.max_spread_bps:
            return []
        mid = book.mid
        if mid <= 0:
            return []

        atr = atr_wilder(candles_5m, 14)
        if not atr_pct_ok(atr, mid, min_pct=self.atr_pct_min):
            return []

        vwap = session_or_rolling_vwap(candles_5m)
        close = float(candles_5m[-1].close)

        last_funding, prior = prior_funding_rates(stamps, asof=now)
        if last_funding is None:
            # Fall back to book.funding_rate with empty prior → no entry
            last_funding = float(book.funding_rate)
            prior = []

        side = entry_signal(
            close=close,
            vwap=vwap,
            atr=atr,
            last_funding=float(last_funding),
            prior_funding=prior,
            funding_floor=self.funding_floor,
        )
        if side is None:
            return []

        # Re-check stretch with configured mult (entry_signal uses default)
        crowd = stretch_direction(
            close, vwap, atr, float(last_funding), stretch_mult=self.stretch_atr_mult
        )
        if crowd is None:
            return []
        side = fade_side_for_crowd(crowd)

        return self._build_open(
            symbol=symbol,
            side=side,
            mid=mid,
            atr=atr,
            vwap=vwap,
            funding=float(last_funding),
            unlocked_leverage=unlocked_leverage,
            clock=now,
            stamps=stamps,
        )

    def _build_open(
        self,
        *,
        symbol: str,
        side: Side,
        mid: float,
        atr: float,
        vwap: float,
        funding: float,
        unlocked_leverage: float,
        clock: datetime,
        stamps: Sequence[Any],
    ) -> list[TradeIntent]:
        stop_dist = stop_distance_px(atr, mid)
        if stop_dist <= 0 or mid <= 0:
            return []
        if side == Side.LONG:
            stop = mid - stop_dist
            take_profit = mid + 1.5 * stop_dist
        else:
            stop = mid + stop_dist
            take_profit = mid - 1.5 * stop_dist

        target_move_bps = (1.5 * stop_dist / mid) * 10_000.0
        expected_edge_bps = max(0.0, target_move_bps - self.round_trip_fee_bps)
        if expected_edge_bps <= 0:
            return []

        lev = min(float(unlocked_leverage), 3.0, float(self.leverage))
        nxt = next_funding_ts(stamps, clock)
        meta: dict[str, Any] = {
            "setup": "funding_extreme_fade",
            "urgency": "normal",
            "atr_5m": atr,
            "vwap": vwap,
            "funding": funding,
            "oi_known": False,
            "stop_distance": stop_dist,
            "trail_atr_mult": TRAIL_ATR_MULT,
            "max_hold_bars_5m": MAX_HOLD_BARS_5M,
            "next_funding_ts": nxt.isoformat() if nxt else None,
            "hybrid_add": False,
        }
        self._live[symbol] = {
            "bars_open": 0,
            "max_hold": MAX_HOLD_BARS_5M,
            "stop_distance": stop_dist,
            "atr_at_entry": atr,
            "entry": mid,
            "side": side,
            "effective_stop": stop,
            "original_size_usd": self.size_usd,
            "reached_1r": False,
            "next_funding_ts": nxt.isoformat() if nxt else None,
        }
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
        stamps: Sequence[Any],
        clock: datetime,
    ) -> list[TradeIntent]:
        live = self._live.setdefault(
            symbol,
            {
                "bars_open": 0,
                "max_hold": MAX_HOLD_BARS_5M,
                "stop_distance": abs(position.avg_entry - position.effective_stop),
                "atr_at_entry": abs(position.avg_entry - position.effective_stop),
                "entry": position.avg_entry,
                "side": position.side,
                "effective_stop": position.effective_stop,
                "original_size_usd": position.avg_entry * position.total_size,
                "reached_1r": False,
                "next_funding_ts": None,
            },
        )
        live["bars_open"] = int(live.get("bars_open", 0)) + 1
        entry = float(live.get("entry", position.avg_entry))
        stop_distance = float(
            live.get("stop_distance")
            or abs(position.avg_entry - position.effective_stop)
        )
        atr_at_entry = float(live.get("atr_at_entry") or stop_distance)
        side = position.side
        mark = book.mid
        current_stop = float(live.get("effective_stop", position.effective_stop))
        reached = bool(live.get("reached_1r"))

        nxt_raw = live.get("next_funding_ts")
        nxt: Optional[datetime] = None
        if isinstance(nxt_raw, str) and nxt_raw:
            try:
                nxt = datetime.fromisoformat(nxt_raw)
            except ValueError:
                nxt = None
        if nxt is None:
            nxt = next_funding_ts(stamps, clock)

        reason, new_stop, reached = manage_exit(
            side=side,
            entry=entry,
            stop_distance=stop_distance,
            atr_at_entry=atr_at_entry,
            mark=mark,
            current_stop=current_stop,
            reached_1r=reached,
            bars_open=int(live["bars_open"]),
            clock=clock,
            next_funding=nxt,
            taker_fee=self.taker_fee,
            max_hold_bars=int(live.get("max_hold", MAX_HOLD_BARS_5M)),
        )
        live["effective_stop"] = new_stop
        live["reached_1r"] = reached

        if reason is not None:
            return [
                TradeIntent(
                    symbol=symbol,
                    side=side,
                    action=IntentAction.CLOSE,
                    entry_price=mark,
                    stop_price=new_stop,
                    size_usd=mark * position.total_size,
                    leverage=position.leverage,
                    is_maker=True,
                    expected_edge_bps=0.0,
                    meta={
                        "reason": reason,
                        "bars_open": live["bars_open"],
                        "effective_stop": new_stop,
                        "reached_1r": reached,
                        "setup": "funding_extreme_fade",
                    },
                )
            ]

        # Hybrid OFF — never ADD
        if self.allow_hybrid_add and position.profit_locked and position.add_count < 1:
            pass  # deliberately unused for this strategy default
        return []
