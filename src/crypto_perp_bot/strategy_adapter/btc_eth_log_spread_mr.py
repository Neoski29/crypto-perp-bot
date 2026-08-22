"""
btc_eth_log_spread_mr — equal-notional BTC/ETH log-spread mean reversion.

Confirmed B:
  spread_t = log(ETH) − log(BTC)
  z lookback L=288; enter |z|≥2; exit |z|≤0.5; hard stop |z|≥3
  z≥2  → SHORT ETH + LONG BTC
  z≤−2 → LONG ETH + SHORT BTC
  1% equity risk on the PAIR; fixed 3× each leg; hybrid OFF
  max 2 new pair entries / UTC day; daily −3% kill (harness)
  corr kill: 30d return corr(BTC,ETH) < 0.7 → flatten; check once/day
"""

from __future__ import annotations

import math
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
LOOKBACK_Z = 288  # 24h of 5m
ENTRY_Z = 2.0
EXIT_Z = 0.5
STOP_Z = 3.0
CORR_LOOKBACK_BARS = 30 * 288  # 30d of 5m
CORR_KILL = 0.7
ATR_PCT_MIN = 0.0010  # 0.10%
MAX_ENTRIES_PER_DAY = 2
PAIR_RISK_PCT = 0.01
LEVERAGE = 3.0
BTC = "BTCUSDT"
ETH = "ETHUSDT"
STD_EPS = 1e-12


def _as_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def _utc_day(ts: datetime) -> date:
    return _as_utc(ts).date()


def log_spread(mid_eth: float, mid_btc: float) -> float:
    """spread = log(ETH) − log(BTC)."""
    if mid_eth <= 0 or mid_btc <= 0:
        return float("nan")
    return math.log(mid_eth) - math.log(mid_btc)


def aligned_log_spreads(
    closes_btc: Sequence[float], closes_eth: Sequence[float]
) -> list[float]:
    n = min(len(closes_btc), len(closes_eth))
    out: list[float] = []
    for i in range(n):
        s = log_spread(float(closes_eth[i]), float(closes_btc[i]))
        if math.isfinite(s):
            out.append(s)
    return out


def zscore_log_spread(
    spreads: Sequence[float],
    *,
    lookback: int = LOOKBACK_Z,
) -> Optional[float]:
    """
    z_t using mean/std of prior `lookback` spreads (exclude current).
    Returns None if insufficient history or std≈0.
    """
    if lookback < 2:
        return None
    # Need lookback prior + current
    if len(spreads) < lookback + 1:
        return None
    current = float(spreads[-1])
    window = [float(x) for x in spreads[-(lookback + 1) : -1]]
    if len(window) < lookback:
        return None
    mean = sum(window) / lookback
    var = sum((x - mean) ** 2 for x in window) / lookback
    std = math.sqrt(var)
    if std < STD_EPS:
        return None
    return (current - mean) / std


def log_spread_std(
    spreads: Sequence[float], *, lookback: int = LOOKBACK_Z
) -> Optional[float]:
    if len(spreads) < lookback + 1:
        return None
    window = [float(x) for x in spreads[-(lookback + 1) : -1]]
    if len(window) < lookback:
        return None
    mean = sum(window) / lookback
    var = sum((x - mean) ** 2 for x in window) / lookback
    std = math.sqrt(var)
    if std < STD_EPS:
        return None
    return std


def simple_returns(closes: Sequence[float]) -> list[float]:
    out: list[float] = []
    for i in range(1, len(closes)):
        a = float(closes[i - 1])
        b = float(closes[i])
        if a <= 0 or b <= 0:
            continue
        out.append((b - a) / a)
    return out


def rolling_corr(
    xs: Sequence[float], ys: Sequence[float], *, lookback: int
) -> Optional[float]:
    """Pearson corr over the last `lookback` paired observations."""
    n = min(len(xs), len(ys))
    if lookback < 3 or n < lookback:
        return None
    a = [float(xs[i]) for i in range(n - lookback, n)]
    b = [float(ys[i]) for i in range(n - lookback, n)]
    ma = sum(a) / lookback
    mb = sum(b) / lookback
    num = sum((a[i] - ma) * (b[i] - mb) for i in range(lookback))
    da = math.sqrt(sum((a[i] - ma) ** 2 for i in range(lookback)))
    db = math.sqrt(sum((b[i] - mb) ** 2 for i in range(lookback)))
    if da < STD_EPS or db < STD_EPS:
        return None
    return num / (da * db)


def atr_pct(candles: Sequence[Candle], price: float) -> float:
    if price <= 0 or len(candles) < 15:
        return 0.0
    atr = atr_wilder(list(candles), 14)
    return atr / price if price > 0 else 0.0


def atr_pct_ok(candles: Sequence[Candle], price: float, min_pct: float = ATR_PCT_MIN) -> bool:
    return atr_pct(candles, price) >= min_pct


def entry_side_from_z(z: float) -> Optional[str]:
    """
    Returns 'short_spread' (short ETH + long BTC) or 'long_spread'
    (long ETH + short BTC), or None.
    """
    if z >= ENTRY_Z:
        return "short_spread"
    if z <= -ENTRY_Z:
        return "long_spread"
    return None


def exit_reason_for_z(
    z: float,
    spread_side: str,
    *,
    corr: Optional[float] = None,
    corr_kill: float = CORR_KILL,
) -> Optional[str]:
    """
    Exit predicates for an open pair.
    short_spread entered at z≥2 → stop if z≥3; TP if |z|≤0.5
    long_spread entered at z≤−2 → stop if z≤−3; TP if |z|≤0.5
    """
    if corr is not None and corr < corr_kill:
        return "corr_kill"
    if abs(z) <= EXIT_Z:
        return "mean_revert"
    if spread_side == "short_spread" and z >= STOP_Z:
        return "stop_z"
    if spread_side == "long_spread" and z <= -STOP_Z:
        return "stop_z"
    return None


def legs_for_spread_side(spread_side: str) -> dict[str, Side]:
    """Map spread side → per-symbol Side."""
    if spread_side == "short_spread":
        # z≥2: SHORT ETH + LONG BTC
        return {BTC: Side.LONG, ETH: Side.SHORT}
    if spread_side == "long_spread":
        # z≤−2: LONG ETH + SHORT BTC
        return {BTC: Side.SHORT, ETH: Side.LONG}
    raise ValueError(f"unknown spread_side {spread_side!r}")


def stop_move_frac(spread_std: float) -> float:
    """Synthetic per-leg stop distance matching risk sizing (floor/cap)."""
    move = max(float(spread_std), 0.002)  # floor 0.2%
    return min(move, 0.15)  # keep liq>stop at 3×


def pair_notional_usd(
    equity: float,
    spread_std: float,
    *,
    risk_pct: float = PAIR_RISK_PCT,
    maker_fee: float = 0.0006,
) -> float:
    """
    Equal USD notional per leg so combined z-stop loss ≈ risk_pct * equity.
    Approx pair P&L ≈ −N * Δspread; at Δz=1, Δspread≈std → N = risk / std.
    Denom uses the same stop_move as synthetic_stop plus RT maker fees so
    risk_engine per-leg check stays ≤ risk_pct.
    """
    if equity <= 0 or spread_std < STD_EPS:
        return 0.0
    move = stop_move_frac(spread_std)
    denom = move + 2.0 * float(maker_fee)
    if denom <= STD_EPS:
        return 0.0
    # 0.999 haircut so per-leg risk_pct_of_equity stays ≤ risk_pct under float noise
    return (equity * risk_pct) / denom * 0.999


def synthetic_stop(entry: float, side: Side, spread_std: float) -> float:
    """Price stop ≈ 1σ log-move for risk/liq gates (strategy exits on z)."""
    move = stop_move_frac(spread_std)
    if side == Side.LONG:
        return entry * (1.0 - move)
    return entry * (1.0 + move)


class BtcEthLogSpreadMR(StrategyAdapter):
    """Pair MR on log(ETH)−log(BTC). Hybrid adds OFF. Emits pair intents via on_pair_bar."""

    name = "btc_eth_log_spread_mr"

    def __init__(
        self,
        *,
        lookback_z: int = LOOKBACK_Z,
        entry_z: float = ENTRY_Z,
        exit_z: float = EXIT_Z,
        stop_z: float = STOP_Z,
        corr_lookback_bars: int = CORR_LOOKBACK_BARS,
        corr_kill: float = CORR_KILL,
        atr_pct_min: float = ATR_PCT_MIN,
        max_entries_per_day: int = MAX_ENTRIES_PER_DAY,
        pair_risk_pct: float = PAIR_RISK_PCT,
        leverage: float = LEVERAGE,
        maker_fee: float = 0.0006,
        taker_fee: float = 0.0008,
        max_spread_bps: float = 3.0,
        allow_hybrid_add: bool = False,
        size_usd: float = 200.0,  # unused; harness/pair sizing overrides
    ) -> None:
        self.lookback_z = int(lookback_z)
        self.entry_z = float(entry_z)
        self.exit_z = float(exit_z)
        self.stop_z = float(stop_z)
        self.corr_lookback_bars = int(corr_lookback_bars)
        self.corr_kill = float(corr_kill)
        self.atr_pct_min = float(atr_pct_min)
        self.max_entries_per_day = int(max_entries_per_day)
        self.pair_risk_pct = float(pair_risk_pct)
        self.leverage = float(leverage)
        self.maker_fee = float(maker_fee)
        self.taker_fee = float(taker_fee)
        self.max_spread_bps = float(max_spread_bps)
        self.allow_hybrid_add = bool(allow_hybrid_add)  # always treated as OFF
        self.size_usd = float(size_usd)
        self._live: dict[str, Any] = {}
        self._pair: dict[str, Any] = {
            "spread_side": None,  # 'short_spread' | 'long_spread' | None
            "entries_today": 0,
            "entries_day": None,  # date
            "last_corr": None,
            "last_corr_day": None,
            "entry_z": None,
            "spread_std": None,
        }

    def on_bar(
        self,
        symbol: str,
        candles: Sequence[Candle],
        book: OrderBookSnapshot,
        *,
        position: Optional[Position] = None,
        **kwargs: Any,
    ) -> list[TradeIntent]:
        """
        Single-symbol path is a no-op unless peer_* kwargs are provided
        (harness should call on_pair_bar instead).
        """
        peer_candles = kwargs.get("peer_candles")
        peer_book = kwargs.get("peer_book")
        if peer_candles is None or peer_book is None:
            return []
        # Allow optional peer-driven call with BTC as anchor
        if symbol.upper() != BTC:
            return []
        return self.on_pair_bar(
            candles_btc=candles,
            candles_eth=peer_candles,
            book_btc=book,
            book_eth=peer_book,
            pos_btc=position,
            pos_eth=kwargs.get("peer_position"),
            equity=float(kwargs.get("equity") or 1000.0),
            clock=kwargs.get("clock"),
            unlocked_leverage=float(kwargs.get("unlocked_leverage") or self.leverage),
        )

    def on_pair_bar(
        self,
        *,
        candles_btc: Sequence[Candle],
        candles_eth: Sequence[Candle],
        book_btc: OrderBookSnapshot,
        book_eth: OrderBookSnapshot,
        pos_btc: Optional[Position],
        pos_eth: Optional[Position],
        equity: float,
        clock: Optional[datetime] = None,
        unlocked_leverage: float = 3.0,
    ) -> list[TradeIntent]:
        c_btc = list(candles_btc)
        c_eth = list(candles_eth)
        if len(c_btc) < self.lookback_z + 2 or len(c_eth) < self.lookback_z + 2:
            return []

        now = _as_utc(clock or book_btc.ts or c_btc[-1].ts)
        day = _utc_day(now)
        self._roll_day(day)

        # Fast path: feed already shares a common timeline (equal length + last ts).
        aligned_fast = (
            len(c_btc) == len(c_eth)
            and int(_as_utc(c_btc[-1].ts).timestamp())
            == int(_as_utc(c_eth[-1].ts).timestamp())
        )
        if aligned_fast:
            closes_btc = [float(c.close) for c in c_btc]
            closes_eth = [float(c.close) for c in c_eth]
        else:
            by_b = {int(_as_utc(c.ts).timestamp()): c for c in c_btc}
            by_e = {int(_as_utc(c.ts).timestamp()): c for c in c_eth}
            common = sorted(set(by_b) & set(by_e))
            if len(common) < self.lookback_z + 2:
                return []
            closes_btc = [float(by_b[t].close) for t in common]
            closes_eth = [float(by_e[t].close) for t in common]

        # z/std only need lookback+1; trim before spread math on long corr windows
        spreads = aligned_log_spreads(
            closes_btc[-(self.lookback_z + 1) :],
            closes_eth[-(self.lookback_z + 1) :],
        )
        z = zscore_log_spread(spreads, lookback=self.lookback_z)
        std = log_spread_std(spreads, lookback=self.lookback_z)

        corr = self._corr_once_per_day(day, closes_btc, closes_eth)

        open_btc = pos_btc is not None and pos_btc.total_size > 0
        open_eth = pos_eth is not None and pos_eth.total_size > 0
        pair_open = open_btc or open_eth

        if pair_open:
            if z is None:
                # Cannot score — hold unless corr kill fires
                if corr is not None and corr < self.corr_kill:
                    return self._close_both(
                        book_btc, book_eth, pos_btc, pos_eth, reason="corr_kill"
                    )
                return []
            return self._manage_open(
                z=z,
                corr=corr,
                book_btc=book_btc,
                book_eth=book_eth,
                pos_btc=pos_btc,
                pos_eth=pos_eth,
            )

        if z is None or std is None:
            return []

        # Flat — maybe enter
        if corr is not None and corr < self.corr_kill:
            return []  # no new entries under corr kill

        if self._pair["entries_today"] >= self.max_entries_per_day:
            return []

        if book_btc.spread_bps > self.max_spread_bps or book_eth.spread_bps > self.max_spread_bps:
            return []
        mid_b = book_btc.mid
        mid_e = book_eth.mid
        if mid_b <= 0 or mid_e <= 0:
            return []

        # Optional dead-tape filter
        if not atr_pct_ok(c_btc, mid_b, self.atr_pct_min):
            return []
        if not atr_pct_ok(c_eth, mid_e, self.atr_pct_min):
            return []

        spread_side = entry_side_from_z(z)
        if spread_side is None:
            return []

        return self._build_open(
            spread_side=spread_side,
            z=z,
            std=std,
            mid_btc=mid_b,
            mid_eth=mid_e,
            equity=equity,
            unlocked_leverage=unlocked_leverage,
            day=day,
        )

    def _roll_day(self, day: date) -> None:
        if self._pair["entries_day"] != day:
            self._pair["entries_day"] = day
            self._pair["entries_today"] = 0

    def _corr_once_per_day(
        self, day: date, closes_btc: Sequence[float], closes_eth: Sequence[float]
    ) -> Optional[float]:
        if self._pair["last_corr_day"] == day and self._pair["last_corr"] is not None:
            return float(self._pair["last_corr"])
        rb = simple_returns(closes_btc)
        re = simple_returns(closes_eth)
        # Align return lengths
        n = min(len(rb), len(re))
        rb, re = rb[:n], re[:n]
        corr = rolling_corr(rb, re, lookback=self.corr_lookback_bars)
        self._pair["last_corr_day"] = day
        self._pair["last_corr"] = corr
        return corr

    def _build_open(
        self,
        *,
        spread_side: str,
        z: float,
        std: float,
        mid_btc: float,
        mid_eth: float,
        equity: float,
        unlocked_leverage: float,
        day: date,
    ) -> list[TradeIntent]:
        notional = pair_notional_usd(
            equity, std, risk_pct=self.pair_risk_pct, maker_fee=self.maker_fee
        )
        if notional <= 0:
            return []
        legs = legs_for_spread_side(spread_side)
        lev = min(float(unlocked_leverage), float(self.leverage), 3.0)
        intents: list[TradeIntent] = []
        for sym, side in ((BTC, legs[BTC]), (ETH, legs[ETH])):
            mid = mid_btc if sym == BTC else mid_eth
            stop = synthetic_stop(mid, side, std)
            meta = {
                "setup": self.name,
                "spread_side": spread_side,
                "z": z,
                "spread_std": std,
                "pair_leg": True,
                "pair_notional": notional,
                "hybrid_add": False,
                "urgency": "normal",
            }
            intents.append(
                TradeIntent(
                    symbol=sym,
                    side=side,
                    action=IntentAction.OPEN,
                    entry_price=mid,
                    stop_price=stop,
                    size_usd=notional,
                    leverage=lev,
                    take_profit=None,
                    is_maker=True,
                    expected_edge_bps=0.0,  # pair edge not single-leg bps
                    meta=meta,
                )
            )
        self._pair["spread_side"] = spread_side
        self._pair["entry_z"] = z
        self._pair["spread_std"] = std
        self._pair["entries_today"] = int(self._pair["entries_today"]) + 1
        self._pair["entries_day"] = day
        self._live[BTC] = {"spread_side": spread_side, "z_entry": z}
        self._live[ETH] = {"spread_side": spread_side, "z_entry": z}
        return intents

    def _manage_open(
        self,
        *,
        z: float,
        corr: Optional[float],
        book_btc: OrderBookSnapshot,
        book_eth: OrderBookSnapshot,
        pos_btc: Optional[Position],
        pos_eth: Optional[Position],
    ) -> list[TradeIntent]:
        spread_side = self._pair.get("spread_side")
        if not spread_side:
            # Infer from open legs
            if pos_btc and pos_eth:
                if pos_btc.side == Side.LONG and pos_eth.side == Side.SHORT:
                    spread_side = "short_spread"
                elif pos_btc.side == Side.SHORT and pos_eth.side == Side.LONG:
                    spread_side = "long_spread"
            if not spread_side:
                # Flatten whatever is open
                return self._close_both(
                    book_btc, book_eth, pos_btc, pos_eth, reason="desync_flatten"
                )

        reason = exit_reason_for_z(
            z, spread_side, corr=corr, corr_kill=self.corr_kill
        )
        if reason is None:
            return []
        return self._close_both(
            book_btc, book_eth, pos_btc, pos_eth, reason=reason, z=z
        )

    def _close_both(
        self,
        book_btc: OrderBookSnapshot,
        book_eth: OrderBookSnapshot,
        pos_btc: Optional[Position],
        pos_eth: Optional[Position],
        *,
        reason: str,
        z: Optional[float] = None,
    ) -> list[TradeIntent]:
        intents: list[TradeIntent] = []
        for sym, book, pos in (
            (BTC, book_btc, pos_btc),
            (ETH, book_eth, pos_eth),
        ):
            if pos is None or pos.total_size <= 0:
                continue
            mid = book.mid
            intents.append(
                TradeIntent(
                    symbol=sym,
                    side=pos.side,
                    action=IntentAction.CLOSE,
                    entry_price=mid,
                    stop_price=pos.effective_stop,
                    size_usd=mid * pos.total_size,
                    leverage=pos.leverage,
                    is_maker=True,
                    expected_edge_bps=0.0,
                    meta={
                        "reason": reason,
                        "setup": self.name,
                        "z": z,
                        "spread_side": self._pair.get("spread_side"),
                        "pair_leg": True,
                    },
                )
            )
        if reason != "desync_flatten":
            self._pair["spread_side"] = None
            self._pair["entry_z"] = None
        return intents
