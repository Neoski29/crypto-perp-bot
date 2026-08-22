"""Real-historical paper feed — walks cached/public 5m USDT-M bars (no random walk)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from crypto_perp_bot.market_data.historical import FundingStamp, SymbolHistory, resample_ohlcv
from crypto_perp_bot.models import Candle, OrderBookSnapshot

DEFAULT_SPREAD_BPS = 1.5
DEFAULT_DEPTH_USD = 250_000.0


class RealHistoricalFeed:
    """Bar-aligned multi-symbol feed over preloaded SymbolHistory."""

    def __init__(
        self,
        histories: dict[str, SymbolHistory],
        *,
        spread_bps: float = DEFAULT_SPREAD_BPS,
        depth_usd: float = DEFAULT_DEPTH_USD,
        lookback_5m: int = 120,
        warmup: Optional[int] = None,
        symbols: Optional[list[str]] = None,
    ) -> None:
        if not histories:
            raise ValueError("histories must be non-empty")
        self.histories: dict[str, SymbolHistory] = {
            str(getattr(h, "symbol", k)).upper().replace("_", ""): h
            for k, h in histories.items()
        }
        if symbols:
            want = [s.upper().replace("_", "") for s in symbols]
            self.symbols = [s for s in want if s in self.histories]
        else:
            self.symbols = list(self.histories.keys())
        if not self.symbols:
            raise ValueError("no symbols available")
        self.spread_bps = spread_bps
        self.depth_usd = depth_usd
        self.lookback_5m = int(warmup if warmup is not None else lookback_5m)
        self.seed = None

        ts_sets = [
            {int(c.ts.timestamp()) for c in self.histories[s].candles_5m}
            for s in self.symbols
        ]
        common = set.intersection(*ts_sets) if len(ts_sets) > 1 else ts_sets[0]
        self.timeline: list[int] = sorted(common)
        if len(self.timeline) < 60:
            primary = self.symbols[0]
            self.timeline = sorted(
                {int(c.ts.timestamp()) for c in self.histories[primary].candles_5m}
            )

        self._by_ts: dict[str, dict[int, Candle]] = {}
        self._funding_by_sym: dict[str, list[FundingStamp]] = {}
        for sym in self.symbols:
            h = self.histories[sym]
            self._by_ts[sym] = {int(c.ts.timestamp()): c for c in h.candles_5m}
            self._funding_by_sym[sym] = list(h.funding)

        # Timeline-aligned candle arrays for O(k) history slices (pair/corr lookbacks).
        self._aligned: dict[str, list[Optional[Candle]]] = {}
        for sym in self.symbols:
            by = self._by_ts[sym]
            self._aligned[sym] = [by.get(ts) for ts in self.timeline]

        self.idx = min(max(self.lookback_5m - 1, 0), max(len(self.timeline) - 1, 0))
        self.bars_elapsed = 0

    @property
    def source(self) -> str:
        srcs = {self.histories[s].source for s in self.symbols}
        if len(srcs) == 1:
            return next(iter(srcs))
        return ",".join(sorted(srcs))

    @property
    def clock(self) -> datetime:
        if not self.timeline:
            return datetime.now(timezone.utc)
        return datetime.fromtimestamp(self.timeline[self.idx], tz=timezone.utc)

    def available_bars(self) -> int:
        return max(0, len(self.timeline) - 1 - self.idx)

    def available_days(self) -> float:
        if len(self.timeline) < 2:
            return 0.0
        return (self.timeline[-1] - self.timeline[0]) / 86400.0

    def remaining_bars(self) -> int:
        return self.available_bars()

    def total_decision_bars(self) -> int:
        return max(0, len(self.timeline) - self.idx)

    def ensure_history_all(self, n: int = 60, symbols=None) -> None:
        self.lookback_5m = max(self.lookback_5m, n)
        _ = symbols

    def reset_to_warmup(self, warmup: Optional[int] = None) -> None:
        w = int(warmup if warmup is not None else self.lookback_5m)
        self.lookback_5m = max(self.lookback_5m, w)
        self.idx = min(max(w - 1, 0), max(len(self.timeline) - 1, 0))
        self.bars_elapsed = 0

    def advance(self, n_bars: int = 1) -> list[dict[str, Any]]:
        if n_bars < 0:
            raise ValueError("n_bars must be >= 0")
        events: list[dict[str, Any]] = []
        for _ in range(n_bars):
            if self.idx >= len(self.timeline) - 1:
                break
            t0 = self.clock
            self.idx += 1
            self.bars_elapsed += 1
            t1 = self.clock
            for sym in self.symbols:
                for stamp in self.funding_events_between(sym, t0, t1):
                    events.append(
                        {
                            "symbol": sym,
                            "ts": int(stamp.ts.timestamp()),
                            "funding_rate": float(stamp.rate),
                            "rate": float(stamp.rate),
                        }
                    )
        return events

    def mid(self, symbol: str) -> float:
        c = self._candle_at(symbol, self.idx)
        return float(c.close) if c else 0.0

    def _candle_at(self, symbol: str, idx: int) -> Optional[Candle]:
        if idx < 0 or idx >= len(self.timeline):
            return None
        ts = self.timeline[idx]
        return self._by_ts.get(symbol, {}).get(ts)

    def _history_to(self, symbol: str, idx: int, n: int) -> list[Candle]:
        start = max(0, idx - n + 1)
        arr = self._aligned.get(symbol)
        if arr is None:
            out: list[Candle] = []
            for i in range(start, idx + 1):
                c = self._candle_at(symbol, i)
                if c is not None:
                    out.append(c)
            return out
        end = min(idx + 1, len(arr))
        start = min(start, end)
        return [c for c in arr[start:end] if c is not None]

    def snapshot(
        self,
        symbol: str,
        *,
        funding_rate: float = 0.0,
        spread_bps: Optional[float] = None,
        **_kwargs: Any,
    ) -> OrderBookSnapshot:
        mid = self.mid(symbol)
        sbps = self.spread_bps if spread_bps is None else spread_bps
        half = mid * (sbps / 10_000.0) / 2.0 if mid > 0 else 0.0
        hist = self._history_to(symbol, self.idx, 288)
        vol = sum(c.volume for c in hist) * mid if hist else 1e9
        return OrderBookSnapshot(
            symbol=symbol,
            bid=mid - half,
            ask=mid + half,
            bid_depth_10bps_usd=self.depth_usd,
            ask_depth_10bps_usd=self.depth_usd * 0.95,
            volume_24h_usd=max(vol, 1e8),
            funding_rate=funding_rate,
            ts=self.clock,
        )

    def funding_rate_at(self, symbol: str, ts: Optional[datetime] = None) -> float:
        when = ts or self.clock
        rate = 0.0
        for s in self._funding_by_sym.get(symbol) or []:
            if s.ts <= when:
                rate = float(s.rate)
            else:
                break
        return rate

    def funding_events_between(
        self, symbol: str, t0: datetime, t1: datetime
    ) -> list[FundingStamp]:
        out: list[FundingStamp] = []
        for s in self._funding_by_sym.get(symbol) or []:
            if t0 < s.ts <= t1:
                out.append(s)
        return out

    def bar_context(
        self,
        symbol: str,
        *,
        funding_rate: Optional[float] = None,
        spread_bps: Optional[float] = None,
    ) -> dict[str, Any]:
        # Need ≥288 bars for session/24h VWAP; keep long history available.
        n_5m = max(self.lookback_5m, 300)
        c5 = self._history_to(symbol, self.idx, n_5m)
        c15 = resample_ohlcv(c5, 3)[-48:]
        c5_long = self._history_to(symbol, self.idx, max(288 * 40, 60))
        c1d = resample_ohlcv(c5_long, 288)[-40:]
        fr = (
            self.funding_rate_at(symbol)
            if funding_rate is None
            else float(funding_rate)
        )
        book = self.snapshot(symbol, funding_rate=fr, spread_bps=spread_bps)
        if c5:
            last = c5[-1].close
            half = book.mid * (book.spread_bps / 10_000.0) / 2.0 if book.mid else 0.0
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
        h = self.histories.get(symbol)
        oi = oi_prev = oi_chg = None
        if h and h.oi_known and c5:
            key = int(c5[-1].ts.timestamp())
            oi = h.oi_by_ts.get(key)
            oi_prev = h.oi_by_ts.get(key - 12 * 300)
            if oi is not None and oi_prev not in (None, 0):
                oi_chg = (oi - oi_prev) / oi_prev
        if len(c5) > 12 and c5[-13].close > 0:
            px_chg = (c5[-1].close - c5[-13].close) / c5[-13].close
        else:
            px_chg = 0.0
        stamps = list(self._funding_by_sym.get(symbol) or [])
        nxt = None
        for s in stamps:
            if s.ts > self.clock:
                nxt = s.ts
                break
        return {
            "candles_5m": c5,
            "candles_15m": c15,
            "candles_1d": c1d,
            "book": book,
            "open_interest": oi,
            "oi_prev": oi_prev,
            "oi_change_pct": oi_chg,
            "oi_known": bool(h.oi_known) if h else False,
            "price_change_1h": px_chg,
            "bar": c5[-1] if c5 else None,
            "prev_close": c5[-2].close if len(c5) >= 2 else None,
            "funding_stamps": stamps,
            "next_funding_ts": nxt,
            "clock": self.clock,
        }

    def data_quality(self) -> dict[str, Any]:
        per: dict[str, Any] = {}
        for sym in self.symbols:
            h = self.histories[sym]
            per[sym] = {
                "source": h.source,
                "bars_5m": len(h.candles_5m),
                "span_days": h.meta.get("span_days"),
                "oi_known": h.oi_known,
                "oi_coverage": round(h.oi_coverage, 4),
                "funding_coverage": round(h.funding_coverage, 4),
                "gap_bars_5m": h.gap_count_5m(),
                "funding_stamps": len(h.funding),
            }
        return {
            "timeline_bars": len(self.timeline),
            "symbols": self.symbols,
            "source": self.source,
            "per_symbol": per,
            "oi_coverage": {s: per[s]["oi_coverage"] for s in self.symbols},
            "funding_coverage": {s: per[s]["funding_coverage"] for s in self.symbols},
            "gaps": {s: per[s]["gap_bars_5m"] for s in self.symbols},
            "oi_known": any(per[s]["oi_known"] for s in self.symbols),
            "notes": [
                "historical OI often unavailable on public REST — oi_known=false",
                f"data_source={self.source}",
            ],
        }
