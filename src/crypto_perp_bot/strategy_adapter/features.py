"""Indicator helpers for VWAP / ATR / RSI features (paper strategy)."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Optional, Sequence

from crypto_perp_bot.models import Candle


def _utc_date(ts: datetime) -> date:
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc).date()


def session_vwap_series(candles: Sequence[Candle]) -> list[float]:
    """
    Session VWAP on each bar, resetting at 00:00 UTC.
    VWAP = sum(typical * vol) / sum(vol); typical = (H+L+C)/3.
    """
    out: list[float] = []
    cum_pv = 0.0
    cum_v = 0.0
    cur_day: Optional[date] = None
    for c in candles:
        d = _utc_date(c.ts)
        if cur_day is None or d != cur_day:
            cur_day = d
            cum_pv = 0.0
            cum_v = 0.0
        typical = (c.high + c.low + c.close) / 3.0
        vol = max(0.0, c.volume)
        cum_pv += typical * vol
        cum_v += vol
        out.append(cum_pv / cum_v if cum_v > 0 else c.close)
    return out


def session_vwap(candles: Sequence[Candle]) -> float:
    series = session_vwap_series(candles)
    return series[-1] if series else 0.0


def true_ranges(candles: Sequence[Candle]) -> list[float]:
    if len(candles) < 2:
        return []
    trs: list[float] = []
    for i in range(1, len(candles)):
        tr = max(
            candles[i].high - candles[i].low,
            abs(candles[i].high - candles[i - 1].close),
            abs(candles[i].low - candles[i - 1].close),
        )
        trs.append(tr)
    return trs


def atr_wilder(candles: Sequence[Candle], period: int = 14) -> float:
    """Wilder ATR on last bar. Needs period+1 candles (period TRs after first)."""
    trs = true_ranges(candles)
    if len(trs) < period:
        if not trs:
            return 0.0
        return sum(trs) / len(trs)
    atr = sum(trs[:period]) / period
    for tr in trs[period:]:
        atr = (atr * (period - 1) + tr) / period
    return atr


def sma(values: Sequence[float], period: int) -> float:
    if len(values) < period or period <= 0:
        return sum(values) / len(values) if values else 0.0
    window = values[-period:]
    return sum(window) / period


def rsi_wilder(closes: Sequence[float], period: int = 14) -> float:
    """Wilder RSI on last close. Returns 50.0 if insufficient data."""
    if len(closes) < period + 1:
        return 50.0
    gains: list[float] = []
    losses: list[float] = []
    for i in range(1, len(closes)):
        delta = closes[i] - closes[i - 1]
        gains.append(max(delta, 0.0))
        losses.append(max(-delta, 0.0))
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def price_change_frac(candles: Sequence[Candle], bars_ago: int) -> Optional[float]:
    """(close_now - close_ago) / close_ago over `bars_ago` bars."""
    if len(candles) <= bars_ago or bars_ago < 1:
        return None
    prior = candles[-(bars_ago + 1)].close
    if prior <= 0:
        return None
    return (candles[-1].close - prior) / prior


def dist_vwap_bps(close: float, vwap: float) -> float:
    if vwap <= 0:
        return 0.0
    return (close - vwap) / vwap * 10_000.0


def rolling_vwap(candles: Sequence[Candle], bars: int = 288) -> float:
    """Volume-weighted typical price over the last `bars` (default 24h of 5m)."""
    if not candles:
        return 0.0
    window = list(candles[-bars:]) if bars > 0 else list(candles)
    cum_pv = 0.0
    cum_v = 0.0
    for c in window:
        typical = (c.high + c.low + c.close) / 3.0
        vol = max(0.0, c.volume)
        cum_pv += typical * vol
        cum_v += vol
    if cum_v <= 0:
        return float(window[-1].close)
    return cum_pv / cum_v


def session_or_rolling_vwap(candles: Sequence[Candle], *, min_session_bars: int = 12) -> float:
    """Prefer UTC session VWAP; fall back to rolling 24h when session is too short."""
    if not candles:
        return 0.0
    series = session_vwap_series(candles)
    # Count bars belonging to the current UTC session
    cur_day = _utc_date(candles[-1].ts)
    session_n = 0
    for c in reversed(candles):
        if _utc_date(c.ts) != cur_day:
            break
        session_n += 1
    if session_n >= min_session_bars and series:
        return float(series[-1])
    return rolling_vwap(candles, 288)


def percentile(values: Sequence[float], pct: float) -> float:
    """Linear-interpolation percentile; pct in [0, 100]."""
    if not values:
        return 0.0
    xs = sorted(float(v) for v in values)
    if len(xs) == 1:
        return xs[0]
    p = max(0.0, min(100.0, float(pct)))
    k = (len(xs) - 1) * (p / 100.0)
    lo = int(k)
    hi = min(lo + 1, len(xs) - 1)
    w = k - lo
    return xs[lo] * (1.0 - w) + xs[hi] * w


def ema(values: Sequence[float], period: int) -> float:
    """Standard EMA on last value. Seed = SMA of first `period` samples."""
    if period <= 0 or len(values) < period:
        return 0.0
    k = 2.0 / (period + 1.0)
    e = sum(float(x) for x in values[:period]) / period
    for x in values[period:]:
        e = float(x) * k + e * (1.0 - k)
    return float(e)


def ema_series(values: Sequence[float], period: int) -> list[float]:
    """Full EMA series aligned to `values`; early bars before seed are 0.0."""
    n = len(values)
    out = [0.0] * n
    if period <= 0 or n < period:
        return out
    k = 2.0 / (period + 1.0)
    e = sum(float(x) for x in values[:period]) / period
    out[period - 1] = float(e)
    for i in range(period, n):
        e = float(values[i]) * k + e * (1.0 - k)
        out[i] = float(e)
    return out


def macd_histogram(
    closes: Sequence[float],
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
) -> float:
    """MACD histogram on last bar: (EMA_fast - EMA_slow) - EMA_signal. 0 if insufficient."""
    need = slow + signal
    if len(closes) < need or fast <= 0 or slow <= 0 or signal <= 0 or fast >= slow:
        return 0.0
    k_f = 2.0 / (fast + 1.0)
    k_s = 2.0 / (slow + 1.0)
    k_sig = 2.0 / (signal + 1.0)
    # Seed EMAs with SMA
    ema_f = sum(float(x) for x in closes[:fast]) / fast
    ema_s = sum(float(x) for x in closes[:slow]) / slow
    # Advance both to index slow-1 first
    for i in range(fast, slow):
        ema_f = float(closes[i]) * k_f + ema_f * (1.0 - k_f)
    # At i=slow-1 both seeded; macd line starts here
    macd_line = ema_f - ema_s
    macd_vals: list[float] = [macd_line]
    for i in range(slow, len(closes)):
        ema_f = float(closes[i]) * k_f + ema_f * (1.0 - k_f)
        ema_s = float(closes[i]) * k_s + ema_s * (1.0 - k_s)
        macd_vals.append(ema_f - ema_s)
    if len(macd_vals) < signal:
        return 0.0
    sig = sum(macd_vals[:signal]) / signal
    for v in macd_vals[signal:]:
        sig = float(v) * k_sig + sig * (1.0 - k_sig)
    return float(macd_vals[-1] - sig)
