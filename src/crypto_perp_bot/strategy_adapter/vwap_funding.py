"""
VwapFundingStrategy (name=vwap_funding_ab) — Setup A (5m VWAP reclaim) + Setup B (funding fade).
Paper intents only; risk/execution decide fills.
"""

from __future__ import annotations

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
    dist_vwap_bps,
    price_change_frac,
    rsi_wilder,
    session_vwap_series,
    sma,
)

# Round-trip taker fee in bps (0.08% × 2)
ROUND_TRIP_TAKER_BPS = 16.0


def clamp_stop(side: Side, proposed: float, current_effective: float) -> float:
    """Never widen: long stop only rises; short stop only falls."""
    if side == Side.LONG:
        return max(proposed, current_effective)
    return min(proposed, current_effective)


def be_plus_fees_stop(side: Side, entry: float, taker_fee: float) -> float:
    """
    Break-even + round-trip taker fees.
    Long: entry * (1 + 2 * taker_fee); short: entry * (1 - 2 * taker_fee).
    """
    if side == Side.LONG:
        return entry * (1.0 + 2.0 * taker_fee)
    return entry * (1.0 - 2.0 * taker_fee)


def trail_stop_at_r(
    side: Side,
    entry: float,
    stop_distance: float,
    mark: float,
    r_hit: float,
    trail_mult: float,
    current_effective: float,
    *,
    taker_fee: float | None = None,
) -> float:
    """
    After reaching `r_hit` R multiples of initial stop_distance:
    - At +1R (r_hit >= 1 and trail_mult used as ATR trail OR caller passes
      the dedicated BE path via be_plus_fees_stop): prefer BE+fees when
      taker_fee is provided and r_hit is in [1.0, 1.5).
    - At +1.5R / +2.5R: trail by trail_mult * stop_distance from mark.
    Never widens vs current_effective.
    """
    # +1R special case: lock to break-even + fees (not merely 1.0×ATR from mark)
    if taker_fee is not None and 1.0 <= r_hit < 1.5:
        proposed = be_plus_fees_stop(side, entry, taker_fee)
        return clamp_stop(side, proposed, current_effective)

    _ = r_hit  # caller decides when R is hit; distance uses trail_mult
    trail_dist = trail_mult * stop_distance
    if side == Side.LONG:
        proposed = mark - trail_dist
    else:
        proposed = mark + trail_dist
    return clamp_stop(side, proposed, current_effective)


class VwapFundingStrategy(StrategyAdapter):
    """Setup A 5m VWAP reclaim + Setup B funding fade with OI gates."""

    name = "vwap_funding_ab"

    def __init__(
        self,
        *,
        vwap_buffer_bps: float = 5.0,
        vol_mult: float = 1.2,
        funding_skip: float = 0.0005,
        funding_fade_enter: float = 0.0008,
        atr_stop_mult: float = 1.0,
        trail_m1: float = 1.0,
        trail_m15: float = 0.75,
        trail_m25: float = 0.5,
        max_hold_bars_5m: int = 48,
        max_hold_bars_5m_b: int = 12,
        rsi_long_max: float = 70.0,
        rsi_short_min: float = 30.0,
        size_usd: float = 200.0,
        leverage: float = 3.0,
        max_spread_bps: float = 3.0,
        oi_trap_pct: float = 0.02,
        round_trip_fee_bps: float = ROUND_TRIP_TAKER_BPS,
        taker_fee: float = 0.0008,
    ) -> None:
        self.vwap_buffer_bps = vwap_buffer_bps
        self.vol_mult = vol_mult
        self.funding_skip = funding_skip
        self.funding_fade_enter = funding_fade_enter
        self.atr_stop_mult = atr_stop_mult
        self.trail_m1 = trail_m1
        self.trail_m15 = trail_m15
        self.trail_m25 = trail_m25
        self.max_hold_bars_5m = max_hold_bars_5m
        self.max_hold_bars_5m_b = max_hold_bars_5m_b
        self.rsi_long_max = rsi_long_max
        self.rsi_short_min = rsi_short_min
        self.size_usd = size_usd
        self.leverage = leverage
        self.max_spread_bps = max_spread_bps
        self.oi_trap_pct = oi_trap_pct
        self.round_trip_fee_bps = round_trip_fee_bps
        self.taker_fee = taker_fee
        # Per-symbol live meta for time-stop / trail (paper)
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
        **_: Any,
    ) -> list[TradeIntent]:
        candles_5m = candles
        if len(candles_5m) < 50:
            return []

        # Resolve OI change
        if oi_change_pct is None:
            if (
                open_interest is not None
                and oi_prev is not None
                and oi_prev != 0
            ):
                oi_change_pct = (open_interest - oi_prev) / oi_prev
        oi_known = oi_change_pct is not None

        if price_change_1h is None:
            price_change_1h = price_change_frac(candles_5m, 12)
            if price_change_1h is None:
                price_change_1h = 0.0

        # --- Manage open position: time stop / ADD; no new OPEN ---
        if position is not None and position.total_size > 0:
            return self._manage_open(
                symbol=symbol,
                candles_5m=candles_5m,
                book=book,
                position=position,
                oi_change_pct=oi_change_pct,
                oi_known=oi_known,
            )

        # Clear stale live state when flat
        self._live.pop(symbol, None)

        # Global gates
        if book.spread_bps > self.max_spread_bps:
            return []

        funding = book.funding_rate
        mid = book.mid
        if mid <= 0:
            return []

        vwap_series = session_vwap_series(candles_5m)
        vwap = vwap_series[-1]
        atr_5m = atr_wilder(candles_5m, 14)
        volumes = [c.volume for c in candles_5m]
        vol_sma20 = sma(volumes, 20)

        closes_1d: list[float] = []
        if candles_1d and len(candles_1d) >= 20:
            closes_1d = [c.close for c in candles_1d]
        rsi_daily = rsi_wilder(closes_1d, 14) if closes_1d else 50.0

        prior = candles_5m[-2]
        cur = candles_5m[-1]
        prior_vwap = vwap_series[-2]
        buf = self.vwap_buffer_bps / 10_000.0

        # --- Setup A ---
        a_long = (
            prior.low < prior_vwap
            and prior.close < prior_vwap
            and cur.close > vwap * (1.0 + buf)
            and cur.volume >= self.vol_mult * vol_sma20
            and rsi_daily <= self.rsi_long_max
            and funding <= self.funding_skip
            and self._oi_gate_long(oi_change_pct, price_change_1h, oi_known)
        )
        a_short = (
            prior.high > prior_vwap
            and prior.close > prior_vwap
            and cur.close < vwap * (1.0 - buf)
            and cur.volume >= self.vol_mult * vol_sma20
            and rsi_daily >= self.rsi_short_min
            and funding >= -self.funding_skip
            and self._oi_gate_short(oi_change_pct, price_change_1h, oi_known)
        )

        if a_long and a_short:
            return []
        if a_long:
            intent = self._build_open(
                symbol=symbol,
                side=Side.LONG,
                setup="A",
                urgency="normal",
                mid=mid,
                atr_5m=atr_5m,
                vwap=vwap,
                funding=funding,
                oi_change_pct=oi_change_pct,
                oi_known=oi_known,
                max_hold=self.max_hold_bars_5m,
                unlocked_leverage=unlocked_leverage,
            )
            return [intent] if intent is not None else []
        if a_short:
            intent = self._build_open(
                symbol=symbol,
                side=Side.SHORT,
                setup="A",
                urgency="normal",
                mid=mid,
                atr_5m=atr_5m,
                vwap=vwap,
                funding=funding,
                oi_change_pct=oi_change_pct,
                oi_known=oi_known,
                max_hold=self.max_hold_bars_5m,
                unlocked_leverage=unlocked_leverage,
            )
            return [intent] if intent is not None else []

        # --- Setup B (only if A silent) ---
        c15 = list(candles_15m) if candles_15m else []
        b_long = False
        b_short = False
        if len(c15) >= 2 and atr_5m > 0:
            # 15m close vs current 5m session VWAP
            prev15, cur15 = c15[-2], c15[-1]
            if (
                funding <= -self.funding_fade_enter
                and prev15.close <= vwap
                and cur15.close > vwap
            ):
                b_long = True
            if (
                funding >= self.funding_fade_enter
                and prev15.close >= vwap
                and cur15.close < vwap
            ):
                b_short = True

        if b_long and b_short:
            return []
        if b_long:
            intent = self._build_open(
                symbol=symbol,
                side=Side.LONG,
                setup="B",
                urgency="low",
                mid=mid,
                atr_5m=atr_5m,
                vwap=vwap,
                funding=funding,
                oi_change_pct=oi_change_pct,
                oi_known=oi_known,
                max_hold=self.max_hold_bars_5m_b,
                unlocked_leverage=unlocked_leverage,
            )
            return [intent] if intent is not None else []
        if b_short:
            intent = self._build_open(
                symbol=symbol,
                side=Side.SHORT,
                setup="B",
                urgency="low",
                mid=mid,
                atr_5m=atr_5m,
                vwap=vwap,
                funding=funding,
                oi_change_pct=oi_change_pct,
                oi_known=oi_known,
                max_hold=self.max_hold_bars_5m_b,
                unlocked_leverage=unlocked_leverage,
            )
            return [intent] if intent is not None else []

        return []

    def _oi_gate_long(
        self,
        oi_change_pct: Optional[float],
        price_change_1h: float,
        oi_known: bool,
    ) -> bool:
        if not oi_known or oi_change_pct is None:
            return True  # pass unknown
        # Reject LONG if OI up > 2% AND price flat/down (trap)
        if oi_change_pct > self.oi_trap_pct and price_change_1h <= 0:
            return False
        return True

    def _oi_gate_short(
        self,
        oi_change_pct: Optional[float],
        price_change_1h: float,
        oi_known: bool,
    ) -> bool:
        if not oi_known or oi_change_pct is None:
            return True
        if oi_change_pct > self.oi_trap_pct and price_change_1h >= 0:
            return False
        return True

    def _build_open(
        self,
        *,
        symbol: str,
        side: Side,
        setup: str,
        urgency: str,
        mid: float,
        atr_5m: float,
        vwap: float,
        funding: float,
        oi_change_pct: Optional[float],
        oi_known: bool,
        max_hold: int,
        unlocked_leverage: float,
    ) -> Optional[TradeIntent]:
        stop_distance = min(self.atr_stop_mult * atr_5m, 0.10 * mid)
        if stop_distance <= 0 or mid <= 0:
            return None

        if side == Side.LONG:
            stop = mid - stop_distance
            take_profit = mid + 1.5 * stop_distance
        else:
            stop = mid + stop_distance
            take_profit = mid - 1.5 * stop_distance

        target_move_bps = (1.5 * stop_distance / mid) * 10_000.0
        expected_edge_bps = max(0.0, target_move_bps - self.round_trip_fee_bps)
        if expected_edge_bps <= 0:
            return None

        lev = min(float(unlocked_leverage), 3.0, float(self.leverage))
        trail = {
            "m1": self.trail_m1,
            "m15": self.trail_m15,
            "m25": self.trail_m25,
        }
        meta: dict[str, Any] = {
            "setup": setup,
            "urgency": urgency,
            "atr_5m": atr_5m,
            "vwap": vwap,
            "funding": funding,
            "oi_change_pct": oi_change_pct,
            "oi_known": oi_known,
            "trail": trail,
            "max_hold_bars_5m": max_hold,
            "stop_distance": stop_distance,
            "r_multiple_targets": [1.0, 1.5, 2.5],
            "dist_vwap_bps": dist_vwap_bps(mid, vwap),
        }
        self._live[symbol] = {
            "bars_open": 0,
            "max_hold": max_hold,
            "stop_distance": stop_distance,
            "entry": mid,
            "side": side,
            "setup": setup,
            "effective_stop": stop,
            "original_size_usd": self.size_usd,
            "trail": trail,
        }
        return TradeIntent(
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

    def _manage_open(
        self,
        *,
        symbol: str,
        candles_5m: Sequence[Candle],
        book: OrderBookSnapshot,
        position: Position,
        oi_change_pct: Optional[float],
        oi_known: bool,
    ) -> list[TradeIntent]:
        live = self._live.setdefault(
            symbol,
            {
                "bars_open": 0,
                "max_hold": self.max_hold_bars_5m,
                "stop_distance": abs(position.avg_entry - position.effective_stop),
                "entry": position.avg_entry,
                "side": position.side,
                "setup": "A",
                "effective_stop": position.effective_stop,
                "original_size_usd": position.avg_entry * position.total_size,
                "trail": {
                    "m1": self.trail_m1,
                    "m15": self.trail_m15,
                    "m25": self.trail_m25,
                },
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
        current_stop = position.effective_stop

        # Never-widen trail helper: tighten toward mark using R multiples
        if stop_distance > 0 and entry > 0:
            if side == Side.LONG:
                r_now = (mark - entry) / stop_distance
            else:
                r_now = (entry - mark) / stop_distance
            trail = live.get("trail") or {}
            proposed = None
            if r_now >= 2.5:
                mult = float(trail.get("m25", self.trail_m25))
                proposed = trail_stop_at_r(
                    side,
                    entry,
                    stop_distance,
                    mark,
                    r_now,
                    mult,
                    current_stop,
                )
            elif r_now >= 1.5:
                mult = float(trail.get("m15", self.trail_m15))
                proposed = trail_stop_at_r(
                    side,
                    entry,
                    stop_distance,
                    mark,
                    r_now,
                    mult,
                    current_stop,
                )
            elif r_now >= 1.0:
                # +1R → break-even + fees (NOT merely trail_m1 × ATR from mark)
                proposed = trail_stop_at_r(
                    side,
                    entry,
                    stop_distance,
                    mark,
                    r_now,
                    float(trail.get("m1", self.trail_m1)),
                    current_stop,
                    taker_fee=self.taker_fee,
                )
            if proposed is not None:
                # Store tightened stop; emit CLOSE only on time/stop breach
                live["effective_stop"] = proposed
                current_stop = proposed

        intents: list[TradeIntent] = []

        # Stop hit → CLOSE
        hit_stop = (
            (side == Side.LONG and mark <= current_stop)
            or (side == Side.SHORT and mark >= current_stop)
        )
        # Time stop
        time_stop = live["bars_open"] >= max_hold

        if hit_stop or time_stop:
            intents.append(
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
                        "reason": "stop_hit" if hit_stop else "time_stop",
                        "bars_open": live["bars_open"],
                        "max_hold_bars_5m": max_hold,
                        "effective_stop": current_stop,
                        "oi_known": oi_known,
                        "oi_change_pct": oi_change_pct,
                    },
                )
            )
            return intents

        # Hybrid ADD only if profit_locked
        if position.profit_locked and position.add_count < 1:
            add_usd = 0.5 * float(live.get("original_size_usd", self.size_usd))
            # Tighter stop = current effective (never widen)
            add_stop = current_stop
            intents.append(
                TradeIntent(
                    symbol=symbol,
                    side=side,
                    action=IntentAction.ADD,
                    entry_price=mark,
                    stop_price=add_stop,
                    size_usd=add_usd,
                    leverage=position.leverage,
                    is_maker=True,
                    expected_edge_bps=0.0,
                    meta={
                        "add": True,
                        "setup": live.get("setup", "A"),
                        "oi_known": oi_known,
                    },
                )
            )
        return intents

