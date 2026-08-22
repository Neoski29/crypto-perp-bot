"""Paper market data feed / sim candles and order-book snapshots."""

from __future__ import annotations

import random
from datetime import timedelta
from typing import Any, Iterable, Optional

from crypto_perp_bot.config.settings import (
    MAX_SPREAD_BPS,
    MIN_DEPTH_USD_10BPS,
    PAPER_STARTER_TRADE_LIMIT,
    PREFERRED_STARTERS,
    TOP_N_BY_VOLUME,
)
from crypto_perp_bot.models import Candle, OrderBookSnapshot, utcnow

# Simulated top-20 USDT-M by volume (static paper universe)
TOP20_USDTM = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "BNBUSDT",
    "ADAUSDT",
    "AVAXUSDT",
    "LINKUSDT",
    "DOTUSDT",
    "MATICUSDT",
    "LTCUSDT",
    "ATOMUSDT",
    "UNIUSDT",
    "NEARUSDT",
    "APTUSDT",
    "ARBUSDT",
    "OPUSDT",
    "SUIUSDT",
    "INJUSDT",
)

# Rough mid prices for paper sim
_DEFAULT_MIDS = {
    "BTCUSDT": 95_000.0,
    "ETHUSDT": 3_500.0,
    "SOLUSDT": 180.0,
}


class PaperFeed:
    """Deterministic-ish paper feed with configurable liquidity quality."""

    def __init__(self, seed: int = 42) -> None:
        self.seed = seed
        self.rng = random.Random(seed)
        self._mids = dict(_DEFAULT_MIDS)
        self._oi: dict[str, float] = {}
        self._hist_5m: dict[str, list[Candle]] = {}
        self._clock = utcnow().replace(second=0, microsecond=0)
        minute_floor = (self._clock.minute // 5) * 5
        self._clock = self._clock.replace(minute=minute_floor)
        self.bars_elapsed = 0
        for sym in TOP20_USDTM:
            if sym not in self._mids:
                self._mids[sym] = 10.0 + self.rng.random() * 90.0
            self._oi[sym] = 1_000_000.0 * (1.0 + self.rng.random())

    def mid(self, symbol: str) -> float:
        return self._mids.get(symbol, 100.0)

    def ensure_history(self, symbol: str, n: int = 60) -> None:
        """Backfill deterministic 5m candles so strategy has enough lookback."""
        hist = self._hist_5m.setdefault(symbol, [])
        if len(hist) >= n:
            return
        need = n - len(hist)
        # Build older bars ending just before current clock / last bar
        if hist:
            end_ts = hist[0].ts
            price = hist[0].open
        else:
            end_ts = self._clock
            price = self.mid(symbol)
        start_price = price
        # Walk forward from a slightly earlier price into `need` bars
        ts0 = end_ts - timedelta(minutes=5 * need)
        price = start_price * 0.99
        built: list[Candle] = []
        for i in range(need):
            ret = self.rng.gauss(0, 0.0015)
            o = price
            c = price * (1 + ret)
            h = max(o, c) * (1 + abs(self.rng.gauss(0, 0.0005)))
            l = min(o, c) * (1 - abs(self.rng.gauss(0, 0.0005)))
            vol = abs(self.rng.gauss(100, 20))
            built.append(
                Candle(
                    symbol=symbol,
                    ts=ts0 + timedelta(minutes=5 * i),
                    open=o,
                    high=h,
                    low=l,
                    close=c,
                    volume=vol,
                )
            )
            price = c
        self._hist_5m[symbol] = built + hist
        if not hist:
            self._mids[symbol] = price

    def ensure_history_all(self, n: int = 60, symbols: Optional[Iterable[str]] = None) -> None:
        for sym in symbols or TOP20_USDTM:
            self.ensure_history(sym, n=n)

    def advance(self, n_bars: int = 1) -> None:
        """Advance the paper clock by n 5m bars; append candles for all symbols."""
        if n_bars < 0:
            raise ValueError("n_bars must be >= 0")
        # Ensure at least a short history so append continues a series
        for sym in TOP20_USDTM:
            if sym not in self._hist_5m or not self._hist_5m[sym]:
                self.ensure_history(sym, n=60)
        for _ in range(n_bars):
            self._clock = self._clock + timedelta(minutes=5)
            self.bars_elapsed += 1
            for sym in TOP20_USDTM:
                self._append_5m(sym)

    def _append_5m(self, symbol: str) -> Candle:
        price = self.mid(symbol)
        ret = self.rng.gauss(0, 0.0015)
        o = price
        c = price * (1 + ret)
        h = max(o, c) * (1 + abs(self.rng.gauss(0, 0.0005)))
        l = min(o, c) * (1 - abs(self.rng.gauss(0, 0.0005)))
        vol = abs(self.rng.gauss(100, 20))
        # Mild OI drift
        self._oi[symbol] = max(1.0, self._oi[symbol] * (1.0 + self.rng.gauss(0, 0.001)))
        candle = Candle(
            symbol=symbol,
            ts=self._clock,
            open=o,
            high=h,
            low=l,
            close=c,
            volume=vol,
        )
        hist = self._hist_5m.setdefault(symbol, [])
        hist.append(candle)
        if len(hist) > 2000:
            del hist[:-1500]
        self._mids[symbol] = c
        return candle


    def snapshot(
        self,
        symbol: str,
        *,
        spread_bps: Optional[float] = None,
        depth_usd: Optional[float] = None,
        volume_24h: Optional[float] = None,
        funding_rate: float = 0.0001,
        blow_spread: bool = False,
        thin_depth: bool = False,
    ) -> OrderBookSnapshot:
        mid = self.mid(symbol)
        if blow_spread:
            sbps = MAX_SPREAD_BPS * 3
        elif spread_bps is not None:
            sbps = spread_bps
        else:
            sbps = 1.5 if symbol in PREFERRED_STARTERS else 2.5 + self.rng.random()
        half = mid * (sbps / 10_000.0) / 2.0
        bid = mid - half
        ask = mid + half
        if thin_depth:
            depth = MIN_DEPTH_USD_10BPS * 0.2
        elif depth_usd is not None:
            depth = depth_usd
        else:
            depth = (
                MIN_DEPTH_USD_10BPS * 5
                if symbol in PREFERRED_STARTERS
                else MIN_DEPTH_USD_10BPS * (0.8 + self.rng.random())
            )
        vol = volume_24h
        if vol is None:
            base = 5e9 if symbol == "BTCUSDT" else 2e9 if symbol == "ETHUSDT" else 5e7
            vol = base * (0.8 + self.rng.random() * 0.4)
        return OrderBookSnapshot(
            symbol=symbol,
            bid=bid,
            ask=ask,
            bid_depth_10bps_usd=depth,
            ask_depth_10bps_usd=depth * 0.95,
            volume_24h_usd=vol,
            funding_rate=funding_rate,
        )

    def candles(
        self, symbol: str, n: int = 50, timeframe_min: int = 5
    ) -> list[Candle]:
        mid = self.mid(symbol)
        out: list[Candle] = []
        now = utcnow().replace(second=0, microsecond=0)
        minute_floor = (now.minute // timeframe_min) * timeframe_min
        end = now.replace(minute=minute_floor) - timedelta(minutes=timeframe_min)
        ts0 = end - timedelta(minutes=timeframe_min * (n - 1))
        price = mid * 0.99
        local_rng = random.Random(self.rng.random())
        for i in range(n):
            ret = local_rng.gauss(0, 0.0015)
            o = price
            c = price * (1 + ret)
            h = max(o, c) * (1 + abs(local_rng.gauss(0, 0.0005)))
            l = min(o, c) * (1 - abs(local_rng.gauss(0, 0.0005)))
            vol = abs(local_rng.gauss(100, 20))
            out.append(
                Candle(
                    symbol=symbol,
                    ts=ts0 + timedelta(minutes=timeframe_min * i),
                    open=o,
                    high=h,
                    low=l,
                    close=c,
                    volume=vol,
                )
            )
            price = c
        if timeframe_min == 5:
            self._mids[symbol] = price
        return out

    def candles_5m(self, symbol: str, n: int = 60) -> list[Candle]:
        n = max(n, 50)
        if symbol in self._hist_5m and len(self._hist_5m[symbol]) >= n:
            return list(self._hist_5m[symbol][-n:])
        # Legacy path: synthesize (also used before first advance/ensure)
        return self.candles(symbol, n=n, timeframe_min=5)

    def candles_15m(self, symbol: str, n: int = 48) -> list[Candle]:
        return self.candles(symbol, n=max(n, 40), timeframe_min=15)

    def candles_1d(self, symbol: str, n: int = 30) -> list[Candle]:
        return self.candles(symbol, n=max(n, 20), timeframe_min=60 * 24)

    def open_interest(self, symbol: str) -> float:
        return self._oi.get(symbol, 1_000_000.0)

    def oi_prev(self, symbol: str, lookback_5m_bars: int = 12) -> float:
        cur = self.open_interest(symbol)
        drift = 0.001 * ((hash(symbol) % 7) - 3) * (lookback_5m_bars / 12.0)
        return cur / (1.0 + drift)

    def oi_change_pct(self, symbol: str) -> float:
        prev = self.oi_prev(symbol)
        if prev == 0:
            return 0.0
        return (self.open_interest(symbol) - prev) / prev

    def bar_context(
        self,
        symbol: str,
        *,
        funding_rate: Optional[float] = None,
        spread_bps: Optional[float] = None,
    ) -> dict[str, Any]:
        if symbol in self._hist_5m and len(self._hist_5m[symbol]) >= 50:
            self.ensure_history(symbol, n=60)
            c5 = list(self._hist_5m[symbol][-60:])
            # Aggregate synthetic higher TFs from 5m history (deterministic, no extra mid walk)
            c15 = self._aggregate_from_5m(symbol, group=3, n=48)
            c1d = self._aggregate_from_5m(symbol, group=288, n=30)
        else:
            c5 = self.candles_5m(symbol, n=60)
            c15 = self.candles_15m(symbol, n=48)
            c1d = self.candles_1d(symbol, n=30)
        fr = 0.0001 if funding_rate is None else funding_rate
        book = self.snapshot(symbol, funding_rate=fr, spread_bps=spread_bps)
        last = c5[-1].close
        half = book.mid * (book.spread_bps / 10_000.0) / 2.0 if book.mid > 0 else 0.0
        book = OrderBookSnapshot(
            symbol=symbol,
            bid=last - half,
            ask=last + half,
            bid_depth_10bps_usd=book.bid_depth_10bps_usd,
            ask_depth_10bps_usd=book.ask_depth_10bps_usd,
            volume_24h_usd=book.volume_24h_usd,
            funding_rate=fr,
            ts=book.ts,
        )
        self._mids[symbol] = last
        oi = self.open_interest(symbol)
        oi_p = self.oi_prev(symbol, 12)
        oi_chg = (oi - oi_p) / oi_p if oi_p else None
        if len(c5) > 12 and c5[-13].close > 0:
            px_chg = (c5[-1].close - c5[-13].close) / c5[-13].close
        else:
            px_chg = 0.0
        return {
            "candles_5m": c5,
            "candles_15m": c15,
            "candles_1d": c1d,
            "book": book,
            "open_interest": oi,
            "oi_prev": oi_p,
            "oi_change_pct": oi_chg,
            "price_change_1h": px_chg,
        }

    def _aggregate_from_5m(self, symbol: str, group: int, n: int) -> list[Candle]:
        """Build higher-timeframe candles by grouping 5m history."""
        hist = self._hist_5m.get(symbol, [])
        if not hist:
            return []
        # Take enough 5m bars
        need = max(group * n, group)
        chunk = hist[-need:]
        out: list[Candle] = []
        i = 0
        while i + group <= len(chunk) and len(out) < n:
            part = chunk[i : i + group]
            out.append(
                Candle(
                    symbol=symbol,
                    ts=part[-1].ts,
                    open=part[0].open,
                    high=max(c.high for c in part),
                    low=min(c.low for c in part),
                    close=part[-1].close,
                    volume=sum(c.volume for c in part),
                )
            )
            i += group
        # If short, pad by repeating last aggregate pattern via legacy candles
        if len(out) < max(2, n // 4):
            return self.candles(symbol, n=n, timeframe_min=5 * group)
        return out[-n:] if len(out) >= n else out

    def atr(self, candles: Iterable[Candle], period: int = 14) -> float:
        cs = list(candles)
        if len(cs) < 2:
            return 0.0
        trs: list[float] = []
        for i in range(1, len(cs)):
            tr = max(
                cs[i].high - cs[i].low,
                abs(cs[i].high - cs[i - 1].close),
                abs(cs[i].low - cs[i - 1].close),
            )
            trs.append(tr)
        window = trs[-period:] if len(trs) >= period else trs
        return sum(window) / len(window) if window else 0.0


def passes_universe_gates(
    book: OrderBookSnapshot,
    max_spread_bps: float = MAX_SPREAD_BPS,
    min_depth_usd: float = MIN_DEPTH_USD_10BPS,
    min_volume_usd: float = 10_000_000.0,
) -> tuple[bool, str]:
    if book.spread_bps > max_spread_bps:
        return False, f"spread {book.spread_bps:.2f} > {max_spread_bps} bps"
    if book.min_depth_10bps_usd < min_depth_usd:
        return (
            False,
            f"depth ${book.min_depth_10bps_usd:,.0f} < ${min_depth_usd:,.0f}",
        )
    if book.volume_24h_usd < min_volume_usd:
        return False, f"volume tier fail ${book.volume_24h_usd:,.0f}"
    return True, "ok"


def select_universe(
    feed: PaperFeed,
    closed_trade_count: int = 0,
    max_spread_bps: float = MAX_SPREAD_BPS,
    min_depth_usd: float = MIN_DEPTH_USD_10BPS,
    top_n: int = TOP_N_BY_VOLUME,
    implement_gates: bool = True,
) -> list[str]:
    if not implement_gates:
        return ["BTCUSDT", "ETHUSDT"]

    ranked = list(TOP20_USDTM[:top_n])
    eligible: list[str] = []
    for sym in ranked:
        book = feed.snapshot(sym)
        ok, _ = passes_universe_gates(book, max_spread_bps, min_depth_usd)
        if ok:
            eligible.append(sym)

    if not eligible:
        return ["BTCUSDT", "ETHUSDT"]

    if closed_trade_count < PAPER_STARTER_TRADE_LIMIT:
        starters = [s for s in PREFERRED_STARTERS if s in eligible]
        if starters:
            return starters
        return [s for s in ("BTCUSDT", "ETHUSDT") if s in eligible] or eligible[:2]

    return eligible
