"""Historical USDT-M OHLCV + funding fetchers (public REST, cached).

Prefer MEXC contract public endpoints. Fall back to Binance / OKX only when
MEXC history is thin or blocked — always label `source` in reports.
No trading keys / VPN / auth hacks.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from crypto_perp_bot.market_data.http import public_ssl_context
from crypto_perp_bot.models import Candle

USER_AGENT = "crypto-perp-bot-paper/0.1 (+public-market-data)"
BARS_PER_DAY_5M = 24 * 12  # 288


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _http_get_json(url: str, timeout: float = 30.0, *, retries: int = 8) -> Any:
    last_err: Exception | None = None
    for attempt in range(max(1, int(retries))):
        req = urllib.request.Request(
            url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}
        )
        try:
            with urllib.request.urlopen(
                req, timeout=timeout, context=public_ssl_context()
            ) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            last_err = exc
            if exc.code in (429, 500, 502, 503, 504) and attempt + 1 < retries:
                time.sleep(min(60.0, 1.5 * (2 ** attempt)))
                continue
            raise
        except (TimeoutError, urllib.error.URLError) as exc:
            last_err = exc
            if attempt + 1 < retries:
                time.sleep(min(30.0, 1.0 * (2 ** attempt)))
                continue
            raise
    if last_err:
        raise last_err
    raise RuntimeError(f"HTTP GET failed for {url}")


def _ts_to_dt(ts: float | int) -> datetime:
    # Accept seconds or milliseconds
    t = float(ts)
    if t > 1e12:
        t = t / 1000.0
    return datetime.fromtimestamp(t, tz=timezone.utc)


def _symbol_mexc(symbol: str) -> str:
    s = symbol.upper().replace("-", "").replace("/", "")
    if "_" in s:
        return s
    if s.endswith("USDT"):
        return s[:-4] + "_USDT"
    return s


def _symbol_okx_swap(symbol: str) -> str:
    s = symbol.upper().replace("_", "").replace("-", "")
    if s.endswith("USDT"):
        return f"{s[:-4]}-USDT-SWAP"
    return f"{s}-USDT-SWAP"


@dataclass
class FundingStamp:
    ts: datetime
    rate: float


@dataclass
class SymbolHistory:
    symbol: str
    candles_5m: list[Candle]
    funding: list[FundingStamp]
    oi_by_ts: dict[int, float] = field(default_factory=dict)  # epoch-sec → OI
    source: str = "unknown"
    oi_known: bool = False
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def oi_coverage(self) -> float:
        if not self.candles_5m:
            return 0.0
        if not self.oi_known or not self.oi_by_ts:
            return 0.0
        hits = 0
        for c in self.candles_5m:
            key = int(c.ts.timestamp())
            if key in self.oi_by_ts or any(
                abs(key - k) <= 300 for k in self.oi_by_ts
            ):
                hits += 1
        return hits / len(self.candles_5m)

    @property
    def funding_coverage(self) -> float:
        """Fraction of expected 8h funding stamps present over the candle span."""
        if not self.candles_5m or not self.funding:
            return 0.0
        t0 = self.candles_5m[0].ts
        t1 = self.candles_5m[-1].ts
        span_h = max((t1 - t0).total_seconds() / 3600.0, 1.0)
        expected = max(int(span_h / 8.0), 1)
        in_span = [f for f in self.funding if t0 <= f.ts <= t1]
        return min(1.0, len(in_span) / expected)

    def gap_count_5m(self) -> int:
        if len(self.candles_5m) < 2:
            return 0
        gaps = 0
        for a, b in zip(self.candles_5m, self.candles_5m[1:]):
            delta = (b.ts - a.ts).total_seconds()
            if delta > 300 + 1:
                # missing bars
                gaps += int(round(delta / 300.0)) - 1
        return gaps


def default_cache_dir(project_root: Optional[Path] = None) -> Path:
    if project_root is None:
        project_root = Path(__file__).resolve().parents[3]
    p = project_root / "data" / "raw"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _cache_path(cache_dir: Path, kind: str, symbol: str, tag: str) -> Path:
    safe = symbol.upper().replace("/", "_")
    return cache_dir / f"{kind}_{safe}_{tag}.json"


def _load_cache(path: Path) -> Optional[Any]:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None


def _save_cache(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload))


# --- MEXC contract ---

def fetch_mexc_contract_klines(
    symbol: str,
    *,
    days: float = 90.0,
    cache_dir: Optional[Path] = None,
    sleep_s: float = 0.12,
) -> tuple[list[Candle], str]:
    """Paginate MEXC contract Min5 klines (~2000 bars/window)."""
    cache_dir = cache_dir or default_cache_dir()
    tag = f"{int(days)}d"
    cpath = _cache_path(cache_dir, "mexc_contract_klines", symbol, tag)
    cached = _load_cache(cpath)
    if cached and cached.get("candles"):
        candles = [
            Candle(
                symbol=symbol,
                ts=_ts_to_dt(row["ts"]),
                open=float(row["o"]),
                high=float(row["h"]),
                low=float(row["l"]),
                close=float(row["c"]),
                volume=float(row["v"]),
            )
            for row in cached["candles"]
        ]
        return candles, cached.get("source", "mexc_contract_cache")

    mexc_sym = _symbol_mexc(symbol)
    end = int(_utcnow().timestamp())
    start = int(end - days * 86400)
    window = 2000 * 300  # ~2000 five-minute bars in seconds
    by_ts: dict[int, Candle] = {}
    cursor = start
    source = "mexc_contract"
    while cursor < end:
        w_end = min(cursor + window, end)
        url = (
            "https://api.mexc.com/api/v1/contract/kline/"
            f"{urllib.parse.quote(mexc_sym)}"
            f"?interval=Min5&start={cursor}&end={w_end}"
        )
        try:
            raw = _http_get_json(url)
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"MEXC contract kline fetch failed: {exc}") from exc
        data = (raw or {}).get("data") or {}
        times = data.get("time") or []
        if not times:
            cursor = w_end + 300
            time.sleep(sleep_s)
            continue
        opens = data.get("open") or data.get("realOpen") or []
        highs = data.get("high") or data.get("realHigh") or []
        lows = data.get("low") or data.get("realLow") or []
        closes = data.get("close") or data.get("realClose") or []
        vols = data.get("vol") or data.get("amount") or [0.0] * len(times)
        for i, t in enumerate(times):
            ts_i = int(t)
            if ts_i < start or ts_i > end:
                continue
            by_ts[ts_i] = Candle(
                symbol=symbol,
                ts=_ts_to_dt(ts_i),
                open=float(opens[i]),
                high=float(highs[i]),
                low=float(lows[i]),
                close=float(closes[i]),
                volume=float(vols[i]),
            )
        cursor = int(times[-1]) + 300
        if cursor <= int(times[0]):
            cursor = w_end + 300
        time.sleep(sleep_s)

    candles = [by_ts[k] for k in sorted(by_ts)]
    _save_cache(
        cpath,
        {
            "source": source,
            "symbol": symbol,
            "candles": [
                {
                    "ts": int(c.ts.timestamp()),
                    "o": c.open,
                    "h": c.high,
                    "l": c.low,
                    "c": c.close,
                    "v": c.volume,
                }
                for c in candles
            ],
        },
    )
    return candles, source


def fetch_mexc_funding_history(
    symbol: str,
    *,
    days: float = 90.0,
    cache_dir: Optional[Path] = None,
    sleep_s: float = 0.1,
) -> tuple[list[FundingStamp], str]:
    cache_dir = cache_dir or default_cache_dir()
    tag = f"{int(days)}d"
    cpath = _cache_path(cache_dir, "mexc_funding", symbol, tag)
    cached = _load_cache(cpath)
    if cached and cached.get("funding"):
        stamps = [
            FundingStamp(ts=_ts_to_dt(row["ts"]), rate=float(row["rate"]))
            for row in cached["funding"]
        ]
        return stamps, cached.get("source", "mexc_funding_cache")

    mexc_sym = _symbol_mexc(symbol)
    cutoff = _utcnow() - timedelta(days=days)
    stamps: list[FundingStamp] = []
    page = 1
    source = "mexc_contract_funding"
    while page <= 40:
        url = (
            "https://api.mexc.com/api/v1/contract/funding_rate/history"
            f"?symbol={urllib.parse.quote(mexc_sym)}&page_num={page}&page_size=100"
        )
        try:
            raw = _http_get_json(url)
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"MEXC funding fetch failed: {exc}") from exc
        data = (raw or {}).get("data") or {}
        rows = data.get("resultList") or []
        if not rows:
            break
        stop = False
        for row in rows:
            ts = _ts_to_dt(row["settleTime"])
            if ts < cutoff:
                stop = True
                continue
            stamps.append(FundingStamp(ts=ts, rate=float(row["fundingRate"])))
        if stop or page >= int(data.get("totalPage") or page):
            break
        page += 1
        time.sleep(sleep_s)

    stamps.sort(key=lambda s: s.ts)
    # de-dupe
    uniq: dict[int, FundingStamp] = {int(s.ts.timestamp()): s for s in stamps}
    stamps = [uniq[k] for k in sorted(uniq)]
    _save_cache(
        cpath,
        {
            "source": source,
            "funding": [{"ts": int(s.ts.timestamp()), "rate": s.rate} for s in stamps],
        },
    )
    return stamps, source


# --- Binance futures proxy (optional) ---

def fetch_binance_futures_klines(
    symbol: str,
    *,
    days: float = 90.0,
    cache_dir: Optional[Path] = None,
    sleep_s: float = 0.15,
) -> tuple[list[Candle], str]:
    cache_dir = cache_dir or default_cache_dir()
    tag = f"{int(days)}d"
    cpath = _cache_path(cache_dir, "binance_fapi_klines", symbol, tag)
    cached = _load_cache(cpath)
    if cached and cached.get("candles"):
        candles = [
            Candle(
                symbol=symbol,
                ts=_ts_to_dt(row["ts"]),
                open=float(row["o"]),
                high=float(row["h"]),
                low=float(row["l"]),
                close=float(row["c"]),
                volume=float(row["v"]),
            )
            for row in cached["candles"]
        ]
        return candles, cached.get("source", "binance_fapi_cache")

    sym = symbol.upper().replace("_", "")
    end_ms = int(_utcnow().timestamp() * 1000)
    start_ms = int(end_ms - days * 86400 * 1000)
    by_ts: dict[int, Candle] = {}
    cursor = start_ms
    base_urls = [
        "https://fapi.binance.com/fapi/v1/klines",
        "https://data-api.binance.vision/fapi/v1/klines",
    ]
    source = "binance_usdtm_futures"
    last_err: Optional[Exception] = None
    while cursor < end_ms:
        ok = False
        for base in base_urls:
            url = (
                f"{base}?symbol={urllib.parse.quote(sym)}"
                f"&interval=5m&startTime={cursor}&limit=1500"
            )
            try:
                rows = _http_get_json(url)
                ok = True
                last_err = None
                break
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                continue
        if not ok:
            raise RuntimeError(f"Binance futures kline fetch failed: {last_err}")
        if not rows:
            break
        for row in rows:
            ts_i = int(row[0] // 1000)
            by_ts[ts_i] = Candle(
                symbol=symbol,
                ts=_ts_to_dt(row[0]),
                open=float(row[1]),
                high=float(row[2]),
                low=float(row[3]),
                close=float(row[4]),
                volume=float(row[5]),
            )
        last_open = int(rows[-1][0])
        next_cursor = last_open + 5 * 60 * 1000
        if next_cursor <= cursor:
            break
        cursor = next_cursor
        time.sleep(sleep_s)

    candles = [by_ts[k] for k in sorted(by_ts)]
    _save_cache(
        cpath,
        {
            "source": source,
            "candles": [
                {
                    "ts": int(c.ts.timestamp()),
                    "o": c.open,
                    "h": c.high,
                    "l": c.low,
                    "c": c.close,
                    "v": c.volume,
                }
                for c in candles
            ],
        },
    )
    return candles, source



def _load_okx_prefetch_klines(
    symbol: str, *, days: float, cache_dir: Path
) -> Optional[tuple[list[Candle], str]]:
    """Read parent-agent prefetch: data/raw/okx_{SYMBOL}_5m.json (rows = OKX arrays)."""
    path = cache_dir / f"okx_{symbol.upper()}_5m.json"
    raw = _load_cache(path)
    if not raw or not raw.get("rows"):
        return None
    cutoff = _utcnow() - timedelta(days=days)
    by_ts: dict[int, Candle] = {}
    for row in raw["rows"]:
        ts = _ts_to_dt(row[0])
        if ts < cutoff:
            continue
        key = int(ts.timestamp())
        by_ts[key] = Candle(
            symbol=symbol,
            ts=ts,
            open=float(row[1]),
            high=float(row[2]),
            low=float(row[3]),
            close=float(row[4]),
            volume=float(row[5]),
        )
    candles = [by_ts[k] for k in sorted(by_ts)]
    if len(candles) < 100:
        return None
    span_days = (candles[-1].ts - candles[0].ts).total_seconds() / 86400.0
    # Reject thin prefetch when caller asks for a much longer window (e.g. 365d)
    if span_days < float(days) * 0.80:
        return None
    src = str(raw.get("source") or "okx")
    label = f"okx_usdtm_swap_prefetch:{src}"
    return candles, label


def _load_okx_prefetch_funding(
    symbol: str, *, days: float, cache_dir: Path
) -> Optional[tuple[list[FundingStamp], str]]:
    """Read parent-agent prefetch: data/raw/okx_{SYMBOL}_funding.json."""
    path = cache_dir / f"okx_{symbol.upper()}_funding.json"
    raw = _load_cache(path)
    if not raw or not raw.get("rows"):
        return None
    cutoff = _utcnow() - timedelta(days=days)
    stamps: list[FundingStamp] = []
    for row in raw["rows"]:
        ts = _ts_to_dt(row.get("fundingTime") or row.get("ts"))
        if ts < cutoff:
            continue
        rate = float(row.get("realizedRate") or row.get("fundingRate") or row.get("rate") or 0.0)
        stamps.append(FundingStamp(ts=ts, rate=rate))
    stamps.sort(key=lambda s: s.ts)
    uniq = {int(s.ts.timestamp()): s for s in stamps}
    stamps = [uniq[k] for k in sorted(uniq)]
    if not stamps:
        return None
    span_days = (stamps[-1].ts - stamps[0].ts).total_seconds() / 86400.0
    # Reject thin prefetch when caller asks for a much longer window (e.g. 365d)
    if span_days < float(days) * 0.80:
        return None
    src = str(raw.get("source") or "okx")
    return stamps, f"okx_funding_prefetch:{src}"


def fetch_okx_swap_klines(
    symbol: str,
    *,
    days: float = 90.0,
    cache_dir: Optional[Path] = None,
    sleep_s: float = 0.25,
) -> tuple[list[Candle], str]:
    """OKX USDT-M swap history (fallback proxy when MEXC/Binance blocked)."""
    cache_dir = cache_dir or default_cache_dir()
    # Prefer offline prefetch written by harness/parent (okx_{SYM}_5m.json)
    pref = _load_okx_prefetch_klines(symbol, days=days, cache_dir=cache_dir)
    if pref is not None:
        return pref
    tag = f"{int(days)}d"
    cpath = _cache_path(cache_dir, "okx_swap_klines", symbol, tag)
    cached = _load_cache(cpath)
    if cached and cached.get("candles"):
        candles = [
            Candle(
                symbol=symbol,
                ts=_ts_to_dt(row["ts"]),
                open=float(row["o"]),
                high=float(row["h"]),
                low=float(row["l"]),
                close=float(row["c"]),
                volume=float(row["v"]),
            )
            for row in cached["candles"]
        ]
        if candles:
            span = (candles[-1].ts - candles[0].ts).total_seconds() / 86400.0
            if span >= float(days) * 0.80:
                return candles, cached.get("source", "okx_swap_cache")

    inst = _symbol_okx_swap(symbol)
    cutoff = _utcnow() - timedelta(days=days)
    by_ts: dict[int, Candle] = {}
    # Seed from thin prefetch / partial cache to reduce API volume
    seed_path = cache_dir / f"okx_{symbol.upper()}_5m.json"
    seed = _load_cache(seed_path)
    if seed and seed.get("rows"):
        for row in seed["rows"]:
            ts = _ts_to_dt(row[0])
            if ts < cutoff:
                continue
            key = int(ts.timestamp())
            by_ts[key] = Candle(
                symbol=symbol,
                ts=ts,
                open=float(row[1]),
                high=float(row[2]),
                low=float(row[3]),
                close=float(row[4]),
                volume=float(row[5]),
            )
    if cached and cached.get("candles"):
        for row in cached["candles"]:
            ts = _ts_to_dt(row["ts"])
            if ts < cutoff:
                continue
            key = int(ts.timestamp())
            by_ts[key] = Candle(
                symbol=symbol,
                ts=ts,
                open=float(row["o"]),
                high=float(row["h"]),
                low=float(row["l"]),
                close=float(row["c"]),
                volume=float(row["v"]),
            )
    after: Optional[str] = None
    if by_ts:
        oldest = min(by_ts)
        after = str(int(oldest * 1000))  # continue older than seed
    source = "okx_usdtm_swap_proxy"
    for _ in range(600):
        url = (
            "https://www.okx.com/api/v5/market/history-candles"
            f"?instId={urllib.parse.quote(inst)}&bar=5m&limit=300"
        )
        if after:
            url += f"&after={after}"
        raw = _http_get_json(url)
        rows = (raw or {}).get("data") or []
        if not rows:
            break
        for row in rows:
            ts = _ts_to_dt(row[0])
            if ts < cutoff:
                continue
            key = int(ts.timestamp())
            by_ts[key] = Candle(
                symbol=symbol,
                ts=ts,
                open=float(row[1]),
                high=float(row[2]),
                low=float(row[3]),
                close=float(row[4]),
                volume=float(row[5]),
            )
        after = rows[-1][0]
        oldest = _ts_to_dt(rows[-1][0])
        if oldest < cutoff:
            break
        time.sleep(sleep_s)

    candles = [by_ts[k] for k in sorted(by_ts)]
    _save_cache(
        cpath,
        {
            "source": source,
            "candles": [
                {
                    "ts": int(c.ts.timestamp()),
                    "o": c.open,
                    "h": c.high,
                    "l": c.low,
                    "c": c.close,
                    "v": c.volume,
                }
                for c in candles
            ],
        },
    )
    return candles, source


def _month_range(start: datetime, end: datetime) -> list[tuple[int, int]]:
    cur = datetime(start.year, start.month, 1, tzinfo=timezone.utc)
    last = datetime(end.year, end.month, 1, tzinfo=timezone.utc)
    out: list[tuple[int, int]] = []
    while cur <= last:
        out.append((cur.year, cur.month))
        if cur.month == 12:
            cur = datetime(cur.year + 1, 1, 1, tzinfo=timezone.utc)
        else:
            cur = datetime(cur.year, cur.month + 1, 1, tzinfo=timezone.utc)
    return out


def _day_range(start: datetime, end: datetime) -> list[datetime]:
    cur = datetime(start.year, start.month, start.day, tzinfo=timezone.utc)
    last = datetime(end.year, end.month, end.day, tzinfo=timezone.utc)
    out: list[datetime] = []
    while cur <= last:
        out.append(cur)
        cur = cur + timedelta(days=1)
    return out


def _http_get_bytes(url: str, timeout: float = 60.0, *, retries: int = 6) -> bytes:
    last_err: Exception | None = None
    for attempt in range(max(1, int(retries))):
        req = urllib.request.Request(
            url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"}
        )
        try:
            with urllib.request.urlopen(
                req, timeout=timeout, context=public_ssl_context()
            ) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            last_err = exc
            if exc.code == 404:
                raise
            if exc.code in (429, 500, 502, 503, 504) and attempt + 1 < retries:
                time.sleep(min(60.0, 1.5 * (2 ** attempt)))
                continue
            raise
        except (TimeoutError, urllib.error.URLError) as exc:
            last_err = exc
            if attempt + 1 < retries:
                time.sleep(min(30.0, 1.0 * (2 ** attempt)))
                continue
            raise
    if last_err:
        raise last_err
    raise RuntimeError(f"HTTP GET failed for {url}")


def _parse_binance_kline_csv(raw: bytes) -> list[tuple[int, float, float, float, float, float]]:
    """Parse Binance Vision kline CSV (header optional). Returns (ts_sec, o,h,l,c,v)."""
    import csv
    import io

    text = raw.decode("utf-8", errors="replace")
    reader = csv.reader(io.StringIO(text))
    rows: list[tuple[int, float, float, float, float, float]] = []
    for row in reader:
        if not row or len(row) < 6:
            continue
        first = str(row[0]).strip()
        if not first or not first[0].isdigit():
            continue
        ts_raw = float(first)
        ts_sec = int(ts_raw / 1000.0) if ts_raw > 1e12 else int(ts_raw)
        rows.append(
            (
                ts_sec,
                float(row[1]),
                float(row[2]),
                float(row[3]),
                float(row[4]),
                float(row[5]),
            )
        )
    return rows


def _parse_binance_funding_csv(raw: bytes) -> list[tuple[int, float]]:
    """Parse Binance Vision funding CSV. Returns (ts_sec, rate)."""
    import csv
    import io

    text = raw.decode("utf-8", errors="replace")
    reader = csv.reader(io.StringIO(text))
    rows: list[tuple[int, float]] = []
    for row in reader:
        if not row or len(row) < 2:
            continue
        first = str(row[0]).strip()
        if not first or not first[0].isdigit():
            continue
        ts_raw = float(first)
        ts_sec = int(ts_raw / 1000.0) if ts_raw > 1e12 else int(ts_raw)
        rate = None
        for cell in row[1:]:
            try:
                val = float(cell)
            except ValueError:
                continue
            # Prefer a funding-rate-sized value over interval-hours (e.g. 8).
            if abs(val) <= 0.05:
                rate = val
            elif rate is None:
                rate = val
        if rate is None or abs(rate) >= 0.05:
            continue
        rows.append((ts_sec, float(rate)))
    return rows


def _unzip_first_csv(blob: bytes) -> bytes:
    import zipfile
    import io

    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
        if not names:
            raise RuntimeError("zip contained no csv")
        return zf.read(names[0])


def fetch_binance_usdm_klines(
    symbol: str,
    *,
    start: datetime,
    end: datetime,
    cache_dir: Optional[Path] = None,
    sleep_s: float = 0.15,
) -> tuple[list[Candle], str]:
    """Binance USDM 5m from data.binance.vision bulk (monthly, daily fallback)."""
    cache_dir = cache_dir or default_cache_dir()
    start = start.astimezone(timezone.utc) if start.tzinfo else start.replace(tzinfo=timezone.utc)
    end = end.astimezone(timezone.utc) if end.tzinfo else end.replace(tzinfo=timezone.utc)
    tag = f"{start.strftime('%Y%m%d')}_{end.strftime('%Y%m%d')}"
    cpath = _cache_path(cache_dir, "binance_usdm_klines", symbol, tag)
    cached = _load_cache(cpath)
    if cached and cached.get("candles"):
        candles = [
            Candle(
                symbol=symbol,
                ts=_ts_to_dt(row["ts"]),
                open=float(row["o"]),
                high=float(row["h"]),
                low=float(row["l"]),
                close=float(row["c"]),
                volume=float(row["v"]),
            )
            for row in cached["candles"]
        ]
        if candles:
            span = (candles[-1].ts - candles[0].ts).total_seconds() / 86400.0
            want = max((end - start).total_seconds() / 86400.0, 1.0)
            if span >= want * 0.80:
                return candles, cached.get("source", "binance_usdm")

    sym = symbol.upper().replace("_", "")
    by_ts: dict[int, Candle] = {}
    now = _utcnow()
    complete_months: list[tuple[int, int]] = []
    daily_days: list[datetime] = []
    for y, m in _month_range(start, end):
        month_end = (
            datetime(y + 1, 1, 1, tzinfo=timezone.utc)
            if m == 12
            else datetime(y, m + 1, 1, tzinfo=timezone.utc)
        ) - timedelta(seconds=1)
        if month_end < now - timedelta(days=2):
            complete_months.append((y, m))
        else:
            m_start = max(start, datetime(y, m, 1, tzinfo=timezone.utc))
            m_end = min(end, now)
            daily_days.extend(_day_range(m_start, m_end))

    errors: list[str] = []
    base = "https://data.binance.vision/data/futures/um"
    for y, m in complete_months:
        url = (
            f"{base}/monthly/klines/{sym}/5m/{sym}-5m-{y}-{m:02d}.zip"
        )
        try:
            blob = _http_get_bytes(url)
            csv_bytes = _unzip_first_csv(blob)
            for ts_sec, o, h, l, c, v in _parse_binance_kline_csv(csv_bytes):
                ts = _ts_to_dt(ts_sec)
                if ts < start or ts > end:
                    continue
                by_ts[ts_sec] = Candle(
                    symbol=symbol, ts=ts, open=o, high=h, low=l, close=c, volume=v
                )
        except Exception as exc:  # noqa: BLE001
            errors.append(f"monthly_{y}-{m:02d}: {exc}")
            # fall through to daily for that month
            m_start = max(start, datetime(y, m, 1, tzinfo=timezone.utc))
            m_end = min(
                end,
                (
                    datetime(y + 1, 1, 1, tzinfo=timezone.utc)
                    if m == 12
                    else datetime(y, m + 1, 1, tzinfo=timezone.utc)
                )
                - timedelta(seconds=1),
            )
            daily_days.extend(_day_range(m_start, m_end))
        time.sleep(sleep_s)

    seen_days = set()
    for day in daily_days:
        key = day.date()
        if key in seen_days:
            continue
        seen_days.add(key)
        url = (
            f"{base}/daily/klines/{sym}/5m/{sym}-5m-{day.strftime('%Y-%m-%d')}.zip"
        )
        try:
            blob = _http_get_bytes(url)
            csv_bytes = _unzip_first_csv(blob)
            for ts_sec, o, h, l, c, v in _parse_binance_kline_csv(csv_bytes):
                ts = _ts_to_dt(ts_sec)
                if ts < start or ts > end:
                    continue
                by_ts[ts_sec] = Candle(
                    symbol=symbol, ts=ts, open=o, high=h, low=l, close=c, volume=v
                )
        except Exception as exc:  # noqa: BLE001
            errors.append(f"daily_{day.date()}: {exc}")
        time.sleep(sleep_s)

    if len(by_ts) < 100:
        # REST fallback (fapi / data-api)
        try:
            rest, _src = fetch_binance_futures_klines_window(
                symbol, start=start, end=end, cache_dir=cache_dir, sleep_s=sleep_s
            )
            for c in rest:
                by_ts[int(c.ts.timestamp())] = c
        except Exception as exc:  # noqa: BLE001
            errors.append(f"rest: {exc}")

    candles = [by_ts[k] for k in sorted(by_ts)]
    if not candles:
        raise RuntimeError(f"Binance USDM 5m empty for {symbol}: {errors}")
    _save_cache(
        cpath,
        {
            "source": "binance_usdm",
            "symbol": symbol,
            "errors": errors,
            "candles": [
                {
                    "ts": int(c.ts.timestamp()),
                    "o": c.open,
                    "h": c.high,
                    "l": c.low,
                    "c": c.close,
                    "v": c.volume,
                }
                for c in candles
            ],
        },
    )
    return candles, "binance_usdm"


def fetch_binance_futures_klines_window(
    symbol: str,
    *,
    start: datetime,
    end: datetime,
    cache_dir: Optional[Path] = None,
    sleep_s: float = 0.15,
) -> tuple[list[Candle], str]:
    """Paginate Binance USDM 5m REST for an explicit UTC window."""
    _ = cache_dir
    start = start.astimezone(timezone.utc) if start.tzinfo else start.replace(tzinfo=timezone.utc)
    end = end.astimezone(timezone.utc) if end.tzinfo else end.replace(tzinfo=timezone.utc)
    sym = symbol.upper().replace("_", "")
    end_ms = int(end.timestamp() * 1000)
    start_ms = int(start.timestamp() * 1000)
    by_ts: dict[int, Candle] = {}
    cursor = start_ms
    base_urls = [
        "https://fapi.binance.com/fapi/v1/klines",
        "https://data-api.binance.vision/fapi/v1/klines",
    ]
    last_err: Optional[Exception] = None
    while cursor < end_ms:
        ok = False
        rows = []
        for base in base_urls:
            url = (
                f"{base}?symbol={urllib.parse.quote(sym)}"
                f"&interval=5m&startTime={cursor}&endTime={end_ms}&limit=1500"
            )
            try:
                rows = _http_get_json(url)
                ok = True
                last_err = None
                break
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                continue
        if not ok:
            raise RuntimeError(f"Binance USDM REST kline fetch failed: {last_err}")
        if not rows:
            break
        for row in rows:
            ts_i = int(row[0] // 1000)
            ts = _ts_to_dt(row[0])
            if ts < start or ts > end:
                continue
            by_ts[ts_i] = Candle(
                symbol=symbol,
                ts=ts,
                open=float(row[1]),
                high=float(row[2]),
                low=float(row[3]),
                close=float(row[4]),
                volume=float(row[5]),
            )
        last_open = int(rows[-1][0])
        next_cursor = last_open + 5 * 60 * 1000
        if next_cursor <= cursor:
            break
        cursor = next_cursor
        time.sleep(sleep_s)
    return [by_ts[k] for k in sorted(by_ts)], "binance_usdm"


def fetch_binance_usdm_funding(
    symbol: str,
    *,
    start: datetime,
    end: datetime,
    cache_dir: Optional[Path] = None,
    sleep_s: float = 0.12,
) -> tuple[list[FundingStamp], str]:
    cache_dir = cache_dir or default_cache_dir()
    start = start.astimezone(timezone.utc) if start.tzinfo else start.replace(tzinfo=timezone.utc)
    end = end.astimezone(timezone.utc) if end.tzinfo else end.replace(tzinfo=timezone.utc)
    tag = f"{start.strftime('%Y%m%d')}_{end.strftime('%Y%m%d')}"
    cpath = _cache_path(cache_dir, "binance_usdm_funding", symbol, tag)
    cached = _load_cache(cpath)
    if cached and cached.get("funding"):
        stamps = [
            FundingStamp(ts=_ts_to_dt(row["ts"]), rate=float(row["rate"]))
            for row in cached["funding"]
        ]
        if stamps:
            return stamps, cached.get("source", "binance_usdm")

    sym = symbol.upper().replace("_", "")
    by_ts: dict[int, FundingStamp] = {}
    errors: list[str] = []
    base = "https://data.binance.vision/data/futures/um"
    now = _utcnow()
    for y, m in _month_range(start, end):
        url = f"{base}/monthly/fundingRate/{sym}/{sym}-fundingRate-{y}-{m:02d}.zip"
        try:
            blob = _http_get_bytes(url)
            csv_bytes = _unzip_first_csv(blob)
            for ts_sec, rate in _parse_binance_funding_csv(csv_bytes):
                ts = _ts_to_dt(ts_sec)
                if ts < start or ts > end:
                    continue
                by_ts[ts_sec] = FundingStamp(ts=ts, rate=rate)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"funding_monthly_{y}-{m:02d}: {exc}")
        time.sleep(sleep_s)

    # REST funding if bulk was thin
    if len(by_ts) < 10:
        cursor = int(start.timestamp() * 1000)
        end_ms = int(end.timestamp() * 1000)
        rest_urls = [
            "https://fapi.binance.com/fapi/v1/fundingRate",
            "https://data-api.binance.vision/fapi/v1/fundingRate",
        ]
        while cursor < end_ms:
            ok = False
            rows = []
            for base_u in rest_urls:
                url = (
                    f"{base_u}?symbol={urllib.parse.quote(sym)}"
                    f"&startTime={cursor}&endTime={end_ms}&limit=1000"
                )
                try:
                    rows = _http_get_json(url)
                    ok = True
                    break
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"funding_rest: {exc}")
                    continue
            if not ok or not rows:
                break
            for row in rows:
                ts = _ts_to_dt(row.get("fundingTime") or row.get("calcTime"))
                if ts < start or ts > end:
                    continue
                rate = float(row.get("fundingRate") or row.get("lastFundingRate") or 0.0)
                by_ts[int(ts.timestamp())] = FundingStamp(ts=ts, rate=rate)
            last_ms = int(rows[-1].get("fundingTime") or rows[-1].get("calcTime") or cursor)
            nxt = last_ms + 1
            if nxt <= cursor:
                break
            cursor = nxt
            time.sleep(sleep_s)

    _ = now
    stamps = [by_ts[k] for k in sorted(by_ts)]
    _save_cache(
        cpath,
        {
            "source": "binance_usdm",
            "errors": errors,
            "funding": [{"ts": int(s.ts.timestamp()), "rate": s.rate} for s in stamps],
        },
    )
    return stamps, "binance_usdm"


def load_symbol_history(
    symbol: str,
    *,
    days: float = 90.0,
    cache_dir: Optional[Path] = None,
    prefer: str = "mexc",
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
) -> SymbolHistory:
    """Load 5m OHLCV + funding for one symbol. Labels source honestly."""
    cache_dir = cache_dir or default_cache_dir()
    errors: list[str] = []
    candles: list[Candle] = []
    source = "none"
    end_dt = end or _utcnow()
    if end_dt.tzinfo is None:
        end_dt = end_dt.replace(tzinfo=timezone.utc)
    else:
        end_dt = end_dt.astimezone(timezone.utc)
    if start is not None:
        start_dt = start if start.tzinfo else start.replace(tzinfo=timezone.utc)
        start_dt = start_dt.astimezone(timezone.utc)
        days = max((end_dt - start_dt).total_seconds() / 86400.0, 1.0)
    else:
        start_dt = end_dt - timedelta(days=float(days))

    # Prefer MEXC public contract REST per product spec; fall back Binance then OKX.
    # Always label `source` in reports.
    # This box: Binance 451, Bybit 403, MEXC contract flaky — prefer OKX SWAP
    # prefetch (okx_{SYM}_5m.json) via fetch_okx_swap_klines.
    # binance_usdm = Vision bulk (or REST) labeled binance_usdm.
    order = []
    pref = (prefer or "mexc").lower()
    if pref in ("binance_usdm", "binance-usdm"):
        order = ["binance_usdm", "binance", "okx", "mexc"]
    elif pref == "binance":
        order = ["binance", "mexc", "okx"]
    elif pref == "okx":
        order = ["okx", "mexc", "binance"]
    else:
        order = ["mexc", "binance", "okx"]

    for name in order:
        try:
            if name == "mexc":
                candles, source = fetch_mexc_contract_klines(
                    symbol, days=days, cache_dir=cache_dir
                )
            elif name == "binance_usdm":
                candles, source = fetch_binance_usdm_klines(
                    symbol, start=start_dt, end=end_dt, cache_dir=cache_dir
                )
            elif name == "binance":
                if start is not None or end is not None:
                    candles, source = fetch_binance_futures_klines_window(
                        symbol, start=start_dt, end=end_dt, cache_dir=cache_dir
                    )
                    source = "binance_usdm"
                else:
                    candles, source = fetch_binance_futures_klines(
                        symbol, days=days, cache_dir=cache_dir
                    )
            else:
                candles, source = fetch_okx_swap_klines(
                    symbol, days=days, cache_dir=cache_dir
                )
            if start is not None or end is not None:
                candles = [c for c in candles if start_dt <= _as_aware(c.ts) <= end_dt]
            # Accept if we got a meaningful span (≥ min(days, 3) days worth or ≥500 bars)
            min_bars = min(int(days * BARS_PER_DAY_5M * 0.5), 500)
            if len(candles) >= max(min_bars, 100):
                break
            errors.append(f"{name}: only {len(candles)} bars")
            candles = []
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{name}: {exc}")
            candles = []

    if not candles:
        raise RuntimeError(
            f"Unable to load historical 5m bars for {symbol}. Attempts: {errors}"
        )

    funding: list[FundingStamp] = []
    funding_source = "none"
    if pref in ("binance_usdm", "binance-usdm", "binance"):
        funding_order = ["binance_usdm", "okx", "mexc"]
    elif pref == "okx":
        funding_order = ["okx", "mexc"]
    else:
        funding_order = ["mexc", "okx"]
    for fname in funding_order:
        try:
            if fname == "binance_usdm":
                funding, funding_source = fetch_binance_usdm_funding(
                    symbol, start=start_dt, end=end_dt, cache_dir=cache_dir
                )
            elif fname == "mexc":
                funding, funding_source = fetch_mexc_funding_history(
                    symbol, days=days, cache_dir=cache_dir
                )
            else:
                funding, funding_source = _fetch_okx_funding(
                    symbol, days=days, cache_dir=cache_dir
                )
            if start is not None or end is not None:
                funding = [f for f in funding if start_dt <= _as_aware(f.ts) <= end_dt]
            if funding:
                break
            errors.append(f"funding_{fname}: empty")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"funding_{fname}: {exc}")
            funding = []

    hist = SymbolHistory(
        symbol=symbol,
        candles_5m=candles,
        funding=funding,
        oi_by_ts={},
        source=source,
        oi_known=False,
        meta={
            "funding_source": funding_source,
            "errors": errors,
            "bars": len(candles),
            "span_days": (
                (candles[-1].ts - candles[0].ts).total_seconds() / 86400.0
                if len(candles) >= 2
                else 0.0
            ),
            "requested_days": days,
            "window_start": start_dt.isoformat(),
            "window_end": end_dt.isoformat(),
        },
    )
    return hist


def _as_aware(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def _fetch_okx_funding(
    symbol: str, *, days: float, cache_dir: Path
) -> tuple[list[FundingStamp], str]:
    pref = _load_okx_prefetch_funding(symbol, days=days, cache_dir=cache_dir)
    if pref is not None:
        return pref
    tag = f"{int(days)}d"
    cpath = _cache_path(cache_dir, "okx_funding", symbol, tag)
    cached = _load_cache(cpath)
    if cached and cached.get("funding"):
        return (
            [
                FundingStamp(ts=_ts_to_dt(r["ts"]), rate=float(r["rate"]))
                for r in cached["funding"]
            ],
            cached.get("source", "okx_funding_cache"),
        )
    inst = _symbol_okx_swap(symbol)
    cutoff = _utcnow() - timedelta(days=days)
    stamps: list[FundingStamp] = []
    after: Optional[str] = None
    for _ in range(50):
        url = (
            "https://www.okx.com/api/v5/public/funding-rate-history"
            f"?instId={urllib.parse.quote(inst)}&limit=100"
        )
        if after:
            url += f"&after={after}"
        raw = _http_get_json(url)
        rows = (raw or {}).get("data") or []
        if not rows:
            break
        for row in rows:
            ts = _ts_to_dt(row["fundingTime"])
            if ts < cutoff:
                continue
            rate = float(row.get("realizedRate") or row.get("fundingRate") or 0.0)
            stamps.append(FundingStamp(ts=ts, rate=rate))
        after = rows[-1]["fundingTime"]
        if _ts_to_dt(rows[-1]["fundingTime"]) < cutoff:
            break
        time.sleep(0.1)
    stamps.sort(key=lambda s: s.ts)
    uniq = {int(s.ts.timestamp()): s for s in stamps}
    stamps = [uniq[k] for k in sorted(uniq)]
    _save_cache(
        cpath,
        {
            "source": "okx_funding_proxy",
            "funding": [{"ts": int(s.ts.timestamp()), "rate": s.rate} for s in stamps],
        },
    )
    return stamps, "okx_funding_proxy"


def load_universe_history(
    symbols: list[str],
    *,
    days: float = 90.0,
    cache_dir: Optional[Path] = None,
    prefer: str = "mexc",
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
) -> dict[str, SymbolHistory]:
    out: dict[str, SymbolHistory] = {}
    for sym in symbols:
        out[sym] = load_symbol_history(
            sym,
            days=days,
            cache_dir=cache_dir,
            prefer=prefer,
            start=start,
            end=end,
        )
    return out


def resample_ohlcv(candles: list[Candle], group: int) -> list[Candle]:
    """Resample 5m candles into higher TF by grouping `group` bars."""
    if group <= 1 or not candles:
        return list(candles)
    out: list[Candle] = []
    i = 0
    n = len(candles)
    while i + group <= n:
        part = candles[i : i + group]
        out.append(
            Candle(
                symbol=part[0].symbol,
                ts=part[-1].ts,
                open=part[0].open,
                high=max(c.high for c in part),
                low=min(c.low for c in part),
                close=part[-1].close,
                volume=sum(c.volume for c in part),
            )
        )
        i += group
    return out
