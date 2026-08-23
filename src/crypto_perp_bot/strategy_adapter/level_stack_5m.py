"""
Level-stack magnets 5m — H9 upgrade (Trader shortlist #3). NOT fib, NOT sweep-reclaim.

BTCUSDT only. Signals from UTC-aligned closed 5m bars. No lookahead.
Paper intents only — never places live orders.

Level stack (closed history only; signal bar excluded)
------------------------------------------------------
  prior-day H/L   : previous UTC calendar day
  prior-week H/L  : previous ISO week (Mon 00:00 → Sun 24:00 UTC)
  Asia H/L        : 00:00–07:00 UTC. Use today's Asia only after 07:00 UTC
                    (session complete); otherwise prior day's Asia.

Entry
-----
First reclaim touch of a stack level (same closed 5m):
  long  (support): bar.low < level < bar.close
  short (resist) : bar.high > level > bar.close
Dual long+short on one bar → skip. Same UTC-day level not reused.
LIMIT at the level — maker 0.02%. Fill on a later 5m only (not the signal).
No VWAP.

Stop
----
Beyond the level by max(0.5%, 1×ATR14 on 5m). Never widen.

Manage
------
TP +2.5R; BE+fees at +1R; time-stop 90m (60–90m band; 90m default).
London+NY session [07:00, 20:00) UTC. Max 6 entries / UTC day.
Hybrid OFF. Risk 2% / lev 3× applied by the paper harness.
Fee floor ~0.14% RT on the 2.5R move (skip if thinner).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional, Sequence, Tuple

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
from crypto_perp_bot.strategy_adapter.h8b_fib_15m import (
    gap_through_limit,
    limit_touched,
    pending_invalidated,
)
from crypto_perp_bot.strategy_adapter.vwap_funding import be_plus_fees_stop, clamp_stop

SYMBOL = "BTCUSDT"
ATR_PERIOD = 14
MIN_STOP_PCT = 0.005  # 0.5%
TP_R = 2.5
BE_R = 1.0
TIME_STOP_MINUTES = 90  # 60–90m band; 90m unless 60 is clearly better
MAX_ENTRIES_PER_DAY = 6
LEVERAGE = 3.0
MAX_SPREAD_BPS = 3.0
RT_FEE_FLOOR = 0.0014
STACK_MAKER_FEE = 0.0002
STACK_TAKER_FEE = 0.0006
SESSION_START_HOUR_UTC = 7
SESSION_END_HOUR_UTC = 20
ASIA_START_HOUR_UTC = 0
ASIA_END_HOUR_UTC = 7
# ~14.5d of 5m so prior ISO week is present even late in the current week
LEVEL_LOOKBACK_5M = 14 * 288 + 48
LEVEL_KEY_DECIMALS = 2


def _as_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def _utc_day(ts: datetime) -> date:
    return _as_utc(ts).date()


def is_5m_bar_close(ts: datetime) -> bool:
    """UTC-aligned 5m open (minute % 5 == 0). Feed walks closed bars only."""
    t = _as_utc(ts)
    return t.minute % 5 == 0 and t.second == 0


def in_london_ny_session(
    ts: datetime,
    *,
    start_hour: int = SESSION_START_HOUR_UTC,
    end_hour: int = SESSION_END_HOUR_UTC,
) -> bool:
    """True if UTC clock is in [start_hour, end_hour) — London open→NY close."""
    t = _as_utc(ts)
    minutes = t.hour * 60 + t.minute
    return int(start_hour) * 60 <= minutes < int(end_hour) * 60


def in_asia_session(ts: datetime) -> bool:
    """Asia session [00:00, 07:00) UTC on the bar's open clock."""
    t = _as_utc(ts)
    return ASIA_START_HOUR_UTC <= t.hour < ASIA_END_HOUR_UTC


def iso_week_monday(ts: datetime) -> date:
    d = _utc_day(ts)
    return d - timedelta(days=d.weekday())


def asia_reference_day(ts: datetime) -> date:
    """Completed Asia session date: today after 07:00 UTC, else yesterday."""
    t = _as_utc(ts)
    if t.hour >= ASIA_END_HOUR_UTC:
        return t.date()
    return t.date() - timedelta(days=1)


def level_key(price: float) -> str:
    return f"{float(price):.{LEVEL_KEY_DECIMALS}f}"


def hl_of(bars: Sequence[Candle]) -> Optional[Tuple[float, float]]:
    if not bars:
        return None
    hi = max(float(c.high) for c in bars)
    lo = min(float(c.low) for c in bars)
    if hi <= 0 or lo <= 0 or hi <= lo:
        return None
    return hi, lo


@dataclass(frozen=True)
class MagnetLevel:
    price: float
    kind: str  # "high" (resistance / short) or "low" (support / long)
    tags: Tuple[str, ...]

    @property
    def key(self) -> str:
        return f"{self.kind}:{level_key(self.price)}"

    @property
    def stack_n(self) -> int:
        return len(self.tags)


def stack_levels(bars_5m: Sequence[Candle], now: datetime) -> list[MagnetLevel]:
    """
    Prior-day / prior-week / completed-Asia H/L from closed bars.

    Signal = last bar; it is excluded so the current 5m cannot leak into levels.
    """
    prior = list(bars_5m)[:-1]
    if not prior:
        return []
    now_u = _as_utc(now)
    day = _utc_day(now_u)
    prior_day = day - timedelta(days=1)
    this_monday = iso_week_monday(now_u)
    prev_monday = this_monday - timedelta(days=7)
    asia_day = asia_reference_day(now_u)

    pd_bars: list[Candle] = []
    pw_bars: list[Candle] = []
    asia_bars: list[Candle] = []
    for c in prior:
        d = _utc_day(c.ts)
        if d == prior_day:
            pd_bars.append(c)
        if prev_monday <= d < this_monday:
            pw_bars.append(c)
        if d == asia_day and in_asia_session(c.ts):
            asia_bars.append(c)

    raw: list[tuple[float, str, str]] = []
    pd = hl_of(pd_bars)
    if pd is not None:
        raw.append((pd[0], "high", "pdh"))
        raw.append((pd[1], "low", "pdl"))
    pw = hl_of(pw_bars)
    if pw is not None:
        raw.append((pw[0], "high", "pwh"))
        raw.append((pw[1], "low", "pwl"))
    asia = hl_of(asia_bars)
    if asia is not None:
        raw.append((asia[0], "high", "asia_h"))
        raw.append((asia[1], "low", "asia_l"))

    grouped: dict[tuple[str, str], list[str]] = {}
    prices: dict[tuple[str, str], float] = {}
    for price, kind, tag in raw:
        key = (kind, level_key(price))
        grouped.setdefault(key, [])
        if tag not in grouped[key]:
            grouped[key].append(tag)
        prices[key] = float(price)
    out = [
        MagnetLevel(price=prices[k], kind=k[0], tags=tuple(grouped[k]))
        for k in grouped
    ]
    out.sort(key=lambda lv: (lv.kind, -lv.stack_n, lv.price))
    return out


def detect_reclaim(
    signal: Candle, levels: Sequence[MagnetLevel]
) -> Optional[Tuple[Side, MagnetLevel]]:
    """
    First-reclaim of a stack level on the closed signal bar.

    Dual long+short → None. Same-side multi-hit: most stacked, then closest to close.
    """
    close = float(signal.close)
    low = float(signal.low)
    high = float(signal.high)
    longs: list[MagnetLevel] = []
    shorts: list[MagnetLevel] = []
    for lv in levels:
        px = float(lv.price)
        if lv.kind == "low" and low < px < close:
            longs.append(lv)
        elif lv.kind == "high" and high > px > close:
            shorts.append(lv)
    if longs and shorts:
        return None
    hits = longs or shorts
    if not hits:
        return None

    def _rank(lv: MagnetLevel) -> tuple:
        return (-lv.stack_n, abs(close - float(lv.price)))

    best = min(hits, key=_rank)
    side = Side.LONG if best.kind == "low" else Side.SHORT
    return side, best


def stop_beyond_level(
    side: Side,
    level: float,
    atr: float,
    *,
    min_pct: float = MIN_STOP_PCT,
) -> Tuple[float, float]:
    """Stop beyond `level` by max(min_pct of level, 1×ATR). Never inside the level."""
    if level <= 0:
        return 0.0, 0.0
    dist = max(float(min_pct) * float(level), max(0.0, float(atr)))
    if dist <= 0:
        return 0.0, 0.0
    if side == Side.LONG:
        return float(level) - dist, dist
    return float(level) + dist, dist


def stop_too_tight(entry: float, stop: float, min_pct: float = MIN_STOP_PCT) -> bool:
    if entry <= 0:
        return True
    return abs(entry - stop) / entry < float(min_pct) - 1e-12


def edge_below_fee_floor(
    entry: float, stop: float, *, tp_r: float = TP_R, floor: float = RT_FEE_FLOOR
) -> bool:
    if entry <= 0:
        return True
    move = tp_r * abs(entry - stop) / entry
    return move < float(floor)


class LevelStack5m(StrategyAdapter):
    """BTCUSDT 5m prior-day/week/Asia magnet reclaim. Hybrid OFF. Risk 2% (paper)."""

    name = "level_stack_5m"
    display_name = "H9-5m"

    def __init__(
        self,
        *,
        size_usd: float = 200.0,
        leverage: float = LEVERAGE,
        max_spread_bps: float = MAX_SPREAD_BPS,
        taker_fee: float = STACK_TAKER_FEE,
        maker_fee: float = STACK_MAKER_FEE,
        allow_hybrid_add: bool = False,
        risk_pct: float = 0.02,
        min_stop_pct: float = MIN_STOP_PCT,
        tp_r: float = TP_R,
        rt_fee_floor: float = RT_FEE_FLOOR,
        time_stop_minutes: int = TIME_STOP_MINUTES,
        max_entries_per_day: int = MAX_ENTRIES_PER_DAY,
        session_filter: bool = True,
        session_start_hour_utc: int = SESSION_START_HOUR_UTC,
        session_end_hour_utc: int = SESSION_END_HOUR_UTC,
        atr_period: int = ATR_PERIOD,
        level_lookback_5m: int = LEVEL_LOOKBACK_5M,
        swing_bars: int = LEVEL_LOOKBACK_5M,  # harness alias; unused for Donchian
    ) -> None:
        self.size_usd = float(size_usd)
        self.leverage = float(leverage)
        self.max_spread_bps = float(max_spread_bps)
        self.taker_fee = float(taker_fee)
        self.maker_fee = float(maker_fee)
        self.allow_hybrid_add = bool(allow_hybrid_add)
        self.risk_pct = float(risk_pct)
        self.min_stop_pct = float(min_stop_pct)
        self.tp_r = float(tp_r)
        self.rt_fee_floor = float(rt_fee_floor)
        self.time_stop_minutes = int(time_stop_minutes)
        self.max_entries_per_day = int(max_entries_per_day)
        self.session_filter = bool(session_filter)
        self.session_start_hour_utc = int(session_start_hour_utc)
        self.session_end_hour_utc = int(session_end_hour_utc)
        self.atr_period = max(1, int(atr_period))
        self.level_lookback_5m = max(288, int(level_lookback_5m))
        self.swing_bars = int(swing_bars) if int(swing_bars) > 0 else self.level_lookback_5m
        self._live: dict[str, dict[str, Any]] = {}
        self._pending: dict[str, dict[str, Any]] = {}
        self._entries_today = 0
        self._entries_day: Optional[date] = None
        self._used_levels: set[str] = set()

    @property
    def time_stop_bars(self) -> int:
        return max(1, int(self.time_stop_minutes) // 5)

    def _in_session(self, ts: datetime) -> bool:
        if not self.session_filter:
            return True
        return in_london_ny_session(
            ts,
            start_hour=self.session_start_hour_utc,
            end_hour=self.session_end_hour_utc,
        )

    def export_state(self) -> dict[str, Any]:
        pending: dict[str, Any] = {}
        for sym, row in self._pending.items():
            pending[sym] = {
                **{k: v for k, v in row.items() if k != "side"},
                "side": row["side"].value if isinstance(row.get("side"), Side) else str(row.get("side")),
                "signal_ts": row["signal_ts"].isoformat() if row.get("signal_ts") else None,
                "day": row["day"].isoformat() if row.get("day") else None,
                "tags": list(row.get("tags") or ()),
            }
        return {
            "entries_today": int(self._entries_today),
            "entries_day": self._entries_day.isoformat() if self._entries_day else None,
            "used_levels": sorted(self._used_levels),
            "pending": pending,
        }

    def import_state(self, raw: Optional[dict[str, Any]]) -> None:
        if not raw:
            return
        self._entries_today = int(raw.get("entries_today") or 0)
        day = raw.get("entries_day")
        self._entries_day = date.fromisoformat(day) if day else None
        self._used_levels = {str(x) for x in (raw.get("used_levels") or [])}
        self._pending.clear()
        for sym, row in (raw.get("pending") or {}).items():
            side_s = str(row.get("side") or "long")
            try:
                side = Side(side_s)
            except ValueError:
                continue
            sig = row.get("signal_ts")
            try:
                sig_ts = datetime.fromisoformat(sig) if sig else None
            except ValueError:
                sig_ts = None
            day_s = row.get("day")
            try:
                pday = date.fromisoformat(day_s) if day_s else None
            except ValueError:
                pday = None
            tags = tuple(str(t) for t in (row.get("tags") or ()))
            self._pending[sym] = {
                "side": side,
                "level": float(row["level"]),
                "stop": float(row["stop"]),
                "stop_distance": float(row.get("stop_distance") or 0.0),
                "take_profit": float(row["take_profit"]) if row.get("take_profit") is not None else None,
                "level_key": str(row.get("level_key") or ""),
                "kind": str(row.get("kind") or ""),
                "tags": tags,
                "atr_5m": float(row.get("atr_5m") or 0.0),
                "signal_ts": sig_ts,
                "day": pday,
                "expected_edge_bps": float(row.get("expected_edge_bps") or 0.0),
            }

    def pending_summary(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for sym, p in self._pending.items():
            side = p["side"]
            side_s = side.value if isinstance(side, Side) else str(side)
            rows.append(
                {
                    "symbol": sym,
                    "side": side_s,
                    "limit": float(p["level"]),
                    "stop": float(p["stop"]),
                    "take_profit": p.get("take_profit"),
                    "tags": list(p.get("tags") or ()),
                    "signal_ts": p["signal_ts"].isoformat() if p.get("signal_ts") else None,
                }
            )
        return rows

    def _roll_day(self, day: date) -> None:
        if self._entries_day != day:
            self._entries_day = day
            self._entries_today = 0
            self._used_levels.clear()
            self._pending.clear()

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
        if symbol.upper().replace("_", "") != SYMBOL:
            return []
        candles_5m = list(candles)
        if len(candles_5m) < self.atr_period + 2:
            return []

        now = _as_utc(clock or book.ts or candles_5m[-1].ts)
        self._roll_day(_utc_day(now))
        bar = candles_5m[-1]
        bar_ts = _as_utc(bar.ts)
        prev_close = float(candles_5m[-2].close) if len(candles_5m) >= 2 else None

        if position is not None and position.total_size > 0:
            self._pending.pop(symbol, None)
            return self._manage_open(
                symbol=symbol,
                book=book,
                position=position,
                bar=bar,
                now=now,
            )

        self._live.pop(symbol, None)

        if not self._in_session(bar_ts):
            self._pending.pop(symbol, None)
            return []

        pending_intents = self._maybe_fill_pending(
            symbol=symbol,
            bar=bar,
            prev_close=prev_close,
            now=now,
            book=book,
            unlocked_leverage=unlocked_leverage,
        )
        if pending_intents:
            return pending_intents

        if not is_5m_bar_close(bar_ts):
            return []
        if book.spread_bps > self.max_spread_bps:
            return []
        if self._entries_today >= self.max_entries_per_day:
            return []
        if symbol in self._pending:
            return []

        levels = stack_levels(candles_5m, bar_ts)
        if not levels:
            return []
        detected = detect_reclaim(bar, levels)
        if detected is None:
            return []
        side, magnet = detected
        entry = float(magnet.price)
        if magnet.key in self._used_levels:
            return []

        atr = atr_wilder(candles_5m, self.atr_period)
        stop, stop_dist = stop_beyond_level(
            side, entry, atr, min_pct=self.min_stop_pct
        )
        if entry <= 0 or stop <= 0 or stop_dist <= 0:
            return []
        if side == Side.LONG and not (stop < entry):
            return []
        if side == Side.SHORT and not (stop > entry):
            return []
        if stop_too_tight(entry, stop, self.min_stop_pct):
            return []
        if edge_below_fee_floor(entry, stop, tp_r=self.tp_r, floor=self.rt_fee_floor):
            return []

        if side == Side.LONG:
            take_profit = entry + self.tp_r * stop_dist
        else:
            take_profit = entry - self.tp_r * stop_dist
        edge_bps = (self.tp_r * stop_dist / entry) * 10_000.0

        self._pending[symbol] = {
            "side": side,
            "level": entry,
            "stop": stop,
            "stop_distance": stop_dist,
            "take_profit": take_profit,
            "level_key": magnet.key,
            "kind": magnet.kind,
            "tags": magnet.tags,
            "atr_5m": float(atr),
            "signal_ts": bar_ts,
            "day": _utc_day(now),
            "expected_edge_bps": edge_bps,
        }
        self._used_levels.add(magnet.key)
        self._entries_today += 1
        self._entries_day = _utc_day(now)
        return []

    def _maybe_fill_pending(
        self,
        *,
        symbol: str,
        bar: Candle,
        prev_close: Optional[float],
        now: datetime,
        book: OrderBookSnapshot,
        unlocked_leverage: float,
    ) -> list[TradeIntent]:
        pending = self._pending.get(symbol)
        if not pending:
            return []
        side: Side = pending["side"]
        level = float(pending["level"])
        stop = float(pending["stop"])
        sig_ts = pending.get("signal_ts")
        if sig_ts is not None:
            age_min = (now - _as_utc(sig_ts)).total_seconds() / 60.0
            if age_min >= self.time_stop_minutes:
                self._pending.pop(symbol, None)
                return []
            # Same 5m that printed the signal — wait for a later bar (no lookahead).
            if int(_as_utc(bar.ts).timestamp()) == int(_as_utc(sig_ts).timestamp()):
                return []

        if pending_invalidated(side, stop, bar):
            self._pending.pop(symbol, None)
            return []
        if book.spread_bps > self.max_spread_bps:
            return []

        gapped = gap_through_limit(side, level, bar, prev_close)
        touched = limit_touched(bar, level)
        if not gapped and not touched:
            return []

        stop_dist = float(pending.get("stop_distance") or abs(level - stop))
        take_profit = pending.get("take_profit")
        edge_bps = float(pending.get("expected_edge_bps") or 0.0)
        lev = min(float(unlocked_leverage), float(self.leverage), 3.0)
        is_maker = touched and not gapped
        self._live[symbol] = {
            "bars_open": 0,
            "opened_ts": now.isoformat(),
            "stop_distance": stop_dist,
            "entry": level,
            "side": side,
            "setup": self.name,
            "effective_stop": stop,
            "take_profit": take_profit,
            "reached_1r": False,
            "level": level,
            "level_key": pending.get("level_key"),
            "tags": pending.get("tags"),
            "atr_5m": pending.get("atr_5m"),
            "original_size_usd": self.size_usd,
            "fill_kind": "maker" if is_maker else "taker_gap",
        }
        self._pending.pop(symbol, None)
        return [
            TradeIntent(
                symbol=symbol,
                side=side,
                action=IntentAction.OPEN,
                entry_price=level,
                stop_price=stop,
                size_usd=self.size_usd,
                leverage=lev,
                take_profit=take_profit,
                is_maker=is_maker,
                limit_price=level,
                expected_edge_bps=edge_bps,
                meta={
                    "setup": self.name,
                    "urgency": "normal" if is_maker else "gap_through",
                    "level": level,
                    "stop": stop,
                    "stop_distance": stop_dist,
                    "tags": list(pending.get("tags") or ()),
                    "kind": pending.get("kind"),
                    "atr_5m": pending.get("atr_5m"),
                    "hybrid_add": False,
                    "risk_pct": self.risk_pct,
                    "tf": "5m",
                    "fill_kind": "maker" if is_maker else "taker_gap",
                    "time_stop_minutes": self.time_stop_minutes,
                },
            )
        ]

    def _manage_open(
        self,
        *,
        symbol: str,
        book: OrderBookSnapshot,
        position: Position,
        bar: Candle,
        now: datetime,
    ) -> list[TradeIntent]:
        live = self._live.setdefault(
            symbol,
            {
                "bars_open": 0,
                "opened_ts": now.isoformat(),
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
            live.get("stop_distance") or abs(entry - position.effective_stop) or 0.0
        )
        side = position.side
        mark = book.mid
        current_stop = float(live.get("effective_stop", position.effective_stop))
        take_profit = live.get("take_profit")
        if take_profit is None and stop_distance > 0:
            if side == Side.LONG:
                take_profit = entry + self.tp_r * stop_distance
            else:
                take_profit = entry - self.tp_r * stop_distance
            live["take_profit"] = take_profit

        if side == Side.LONG:
            fav = float(bar.high)
            adv = float(bar.low)
            r_fav = (fav - entry) / stop_distance if stop_distance > 0 else 0.0
        else:
            fav = float(bar.low)
            adv = float(bar.high)
            r_fav = (entry - fav) / stop_distance if stop_distance > 0 else 0.0
        r_now = 0.0
        if stop_distance > 0 and entry > 0:
            if side == Side.LONG:
                r_now = (mark - entry) / stop_distance
            else:
                r_now = (entry - mark) / stop_distance

        if r_fav >= BE_R:
            live["reached_1r"] = True
            be = be_plus_fees_stop(side, entry, self.taker_fee)
            current_stop = clamp_stop(side, be, current_stop)
            live["effective_stop"] = current_stop

        reason: Optional[str] = None
        force_taker = False
        if take_profit is not None:
            if (side == Side.LONG and fav >= float(take_profit)) or (
                side == Side.SHORT and fav <= float(take_profit)
            ):
                reason = "take_profit_2p5r"
        if reason is None:
            if (side == Side.LONG and adv <= current_stop) or (
                side == Side.SHORT and adv >= current_stop
            ):
                reason = "stop_hit"
                force_taker = True
        if reason is None:
            opened_ts = live.get("opened_ts")
            age_min = 0.0
            if opened_ts:
                try:
                    age_min = (now - datetime.fromisoformat(str(opened_ts))).total_seconds() / 60.0
                except ValueError:
                    age_min = 0.0
            if age_min >= self.time_stop_minutes or int(live["bars_open"]) >= self.time_stop_bars:
                reason = f"time_stop_{self.time_stop_minutes}m"

        if reason is None:
            return []

        return [
            TradeIntent(
                symbol=symbol,
                side=side,
                action=IntentAction.CLOSE,
                entry_price=mark,
                stop_price=current_stop,
                size_usd=mark * position.total_size,
                leverage=position.leverage,
                is_maker=not force_taker,
                expected_edge_bps=0.0,
                meta={
                    "reason": reason,
                    "setup": self.name,
                    "bars_open": live["bars_open"],
                    "r_now": r_now,
                    "effective_stop": current_stop,
                    "reached_1r": bool(live.get("reached_1r")),
                    "tf": "5m",
                    "force_taker": force_taker,
                },
            )
        ]


__all__ = [
    "LevelStack5m",
    "MagnetLevel",
    "ATR_PERIOD",
    "MIN_STOP_PCT",
    "TIME_STOP_MINUTES",
    "MAX_ENTRIES_PER_DAY",
    "SESSION_START_HOUR_UTC",
    "SESSION_END_HOUR_UTC",
    "ASIA_START_HOUR_UTC",
    "ASIA_END_HOUR_UTC",
    "LEVEL_LOOKBACK_5M",
    "STACK_MAKER_FEE",
    "STACK_TAKER_FEE",
    "is_5m_bar_close",
    "in_london_ny_session",
    "in_asia_session",
    "iso_week_monday",
    "asia_reference_day",
    "stack_levels",
    "detect_reclaim",
    "stop_beyond_level",
    "stop_too_tight",
    "edge_below_fee_floor",
    "level_key",
]
