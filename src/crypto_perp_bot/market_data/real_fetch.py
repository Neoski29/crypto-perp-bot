"""Fetch + cache public USDT-M OHLCV / funding (MEXC preferred; Binance proxy fallback)."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from crypto_perp_bot.market_data.http import public_ssl_context

MEXC_BASE = "https://api.mexc.com"
BINANCE_FAPI = "https://fapi.binance.com"
USER_AGENT = "crypto-perp-bot/0.1 (paper-harness; public market data)"
KLINE_PAGE_LIMIT = 2000  # MEXC max per request
DEFAULT_SPREAD_BPS = 1.5


def to_mexc_symbol(symbol: str) -> str:
    s = symbol.upper().replace("-", "").replace("/", "")
    if "_" in s:
        return s
    if s.endswith("USDT"):
        return s[:-4] + "_USDT"
    return s


def from_mexc_symbol(symbol: str) -> str:
    return symbol.upper().replace("_", "")


def _http_get_json(url: str, timeout: float = 30.0) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(
        req, timeout=timeout, context=public_ssl_context()
    ) as resp:
        return json.loads(resp.read().decode("utf-8"))


@dataclass
class FetchMeta:
    source: str
    symbols: list[str]
    interval: str
    days_requested: float
    start_ts: int
    end_ts: int
    oi_available: bool
    notes: list[str]


def _cache_path(raw_dir: Path, kind: str, symbol: str, days: int) -> Path:
    return raw_dir / f"{kind}_{symbol.upper()}_{days}d.json"


def load_or_fetch_universe(
    symbols: list[str],
    *,
    days: int = 90,
    raw_dir: Path | str = "data/raw",
    force_refresh: bool = False,
    sleep_s: float = 0.15,
) -> dict[str, Any]:
    """
    Fetch 5m OHLCV + funding for symbols. Prefer MEXC public REST.
    Cache under raw_dir. Returns bundle with per-symbol series + meta.
    """
    raw_dir = Path(raw_dir)
    raw_dir.mkdir(parents=True, exist_ok=True)
    end = int(datetime.now(timezone.utc).timestamp())
    # align end to 5m floor
    end = end - (end % 300)
    start = end - int(days) * 24 * 3600

    bundle: dict[str, Any] = {
        "meta": {
            "source": "mexc",
            "fallback": None,
            "days_requested": days,
            "start_ts": start,
            "end_ts": end,
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "oi_available": False,
            "notes": [],
        },
        "symbols": {},
    }

    source_used = "mexc"
    for sym in symbols:
        cache = _cache_path(raw_dir, "bundle", sym, days)
        if cache.exists() and not force_refresh:
            with cache.open() as f:
                cached = json.load(f)
            bundle["symbols"][sym] = cached
            if cached.get("source"):
                source_used = cached["source"]
            continue

        try:
            series = _fetch_mexc_symbol(sym, start=start, end=end, sleep_s=sleep_s)
            series["source"] = "mexc"
        except Exception as mexc_err:  # noqa: BLE001 — try Binance proxy
            bundle["meta"]["notes"].append(f"mexc_fail_{sym}: {mexc_err!r}")
            try:
                series = _fetch_binance_symbol(sym, start=start, end=end, sleep_s=sleep_s)
                series["source"] = "binance_usdtm_proxy"
                source_used = "binance_usdtm_proxy"
                bundle["meta"]["fallback"] = "binance_usdtm_proxy"
            except Exception as berr:  # noqa: BLE001
                raise RuntimeError(
                    f"Failed MEXC and Binance for {sym}: mexc={mexc_err!r} binance={berr!r}"
                ) from berr

        with cache.open("w") as f:
            json.dump(series, f)
        bundle["symbols"][sym] = series
        time.sleep(sleep_s)

    bundle["meta"]["source"] = source_used
    # coverage summary
    for sym, series in bundle["symbols"].items():
        kl = series.get("klines_5m") or []
        if kl:
            span_days = (kl[-1]["ts"] - kl[0]["ts"]) / 86400.0
            series["span_days"] = span_days
            series["n_bars"] = len(kl)
        else:
            series["span_days"] = 0.0
            series["n_bars"] = 0
        fr = series.get("funding") or []
        series["n_funding"] = len(fr)
        series["oi_known"] = False  # historical OI not available on public MEXC REST

    index_path = raw_dir / f"index_{days}d_{'_'.join(s.upper() for s in symbols)}.json"
    with index_path.open("w") as f:
        json.dump(
            {
                "meta": bundle["meta"],
                "symbol_files": {
                    s: str(_cache_path(raw_dir, "bundle", s, days).name) for s in symbols
                },
            },
            f,
            indent=2,
        )
    return bundle


def _fetch_mexc_symbol(
    symbol: str, *, start: int, end: int, sleep_s: float
) -> dict[str, Any]:
    mexc_sym = to_mexc_symbol(symbol)
    klines = _fetch_mexc_klines(mexc_sym, start=start, end=end, sleep_s=sleep_s)
    funding = _fetch_mexc_funding_history(mexc_sym, sleep_s=sleep_s)
    # filter funding to window (settleTime is ms)
    funding = [
        f
        for f in funding
        if start <= int(f["ts"]) <= end + 8 * 3600
    ]
    return {
        "symbol": from_mexc_symbol(mexc_sym),
        "mexc_symbol": mexc_sym,
        "klines_5m": klines,
        "funding": funding,
        "oi": [],
        "oi_known": False,
    }


def _fetch_mexc_klines(
    mexc_sym: str, *, start: int, end: int, sleep_s: float
) -> list[dict[str, Any]]:
    """Paginate backwards; MEXC returns ≤2000 bars per call."""
    out: list[dict[str, Any]] = []
    cursor_end = end
    guard = 0
    while cursor_end > start and guard < 40:
        guard += 1
        q = urllib.parse.urlencode(
            {
                "interval": "Min5",
                "start": start,
                "end": cursor_end,
            }
        )
        url = f"{MEXC_BASE}/api/v1/contract/kline/{mexc_sym}?{q}"
        payload = _http_get_json(url)
        if not payload.get("success"):
            raise RuntimeError(f"MEXC kline error: {payload}")
        data = payload.get("data") or {}
        times = data.get("time") or []
        if not times:
            break
        opens = data["open"]
        highs = data["high"]
        lows = data["low"]
        closes = data["close"]
        vols = data.get("vol") or [0.0] * len(times)
        chunk: list[dict[str, Any]] = []
        for i, t in enumerate(times):
            ts = int(t)
            if ts < start or ts > end:
                continue
            chunk.append(
                {
                    "ts": ts,
                    "open": float(opens[i]),
                    "high": float(highs[i]),
                    "low": float(lows[i]),
                    "close": float(closes[i]),
                    "volume": float(vols[i]),
                }
            )
        if not chunk:
            break
        # prepend older chunk
        out = chunk + out
        oldest = int(times[0])
        if oldest <= start:
            break
        cursor_end = oldest - 1
        time.sleep(sleep_s)

    # de-dupe by ts ascending
    by_ts: dict[int, dict[str, Any]] = {}
    for row in out:
        by_ts[int(row["ts"])] = row
    return [by_ts[k] for k in sorted(by_ts)]


def _fetch_mexc_funding_history(mexc_sym: str, *, sleep_s: float) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    page = 1
    total_pages = 1
    while page <= total_pages and page <= 30:
        q = urllib.parse.urlencode(
            {"symbol": mexc_sym, "page_num": page, "page_size": 1000}
        )
        url = f"{MEXC_BASE}/api/v1/contract/funding_rate/history?{q}"
        payload = _http_get_json(url)
        if not payload.get("success"):
            raise RuntimeError(f"MEXC funding history error: {payload}")
        data = payload.get("data") or {}
        total_pages = int(data.get("totalPage") or 1)
        for row in data.get("resultList") or []:
            settle_ms = int(row["settleTime"])
            out.append(
                {
                    "ts": settle_ms // 1000,
                    "funding_rate": float(row["fundingRate"]),
                    "collect_cycle": int(row.get("collectCycle") or 8),
                }
            )
        page += 1
        time.sleep(sleep_s)
    out.sort(key=lambda r: r["ts"])
    return out


def _fetch_binance_symbol(
    symbol: str, *, start: int, end: int, sleep_s: float
) -> dict[str, Any]:
    """Binance USDT-M public proxy (used only if MEXC fails)."""
    sym = symbol.upper().replace("_", "")
    klines: list[dict[str, Any]] = []
    cursor = start * 1000
    end_ms = end * 1000
    guard = 0
    while cursor < end_ms and guard < 40:
        guard += 1
        q = urllib.parse.urlencode(
            {
                "symbol": sym,
                "interval": "5m",
                "startTime": cursor,
                "endTime": end_ms,
                "limit": 1500,
            }
        )
        url = f"{BINANCE_FAPI}/fapi/v1/klines?{q}"
        try:
            rows = _http_get_json(url)
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"Binance klines HTTP {e.code}") from e
        if not rows:
            break
        for r in rows:
            klines.append(
                {
                    "ts": int(r[0]) // 1000,
                    "open": float(r[1]),
                    "high": float(r[2]),
                    "low": float(r[3]),
                    "close": float(r[4]),
                    "volume": float(r[5]),
                }
            )
        last_open = int(rows[-1][0])
        nxt = last_open + 5 * 60 * 1000
        if nxt <= cursor:
            break
        cursor = nxt
        time.sleep(sleep_s)

    funding: list[dict[str, Any]] = []
    cursor = start * 1000
    guard = 0
    while cursor < end_ms and guard < 20:
        guard += 1
        q = urllib.parse.urlencode(
            {
                "symbol": sym,
                "startTime": cursor,
                "endTime": end_ms,
                "limit": 1000,
            }
        )
        url = f"{BINANCE_FAPI}/fapi/v1/fundingRate?{q}"
        try:
            rows = _http_get_json(url)
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"Binance funding HTTP {e.code}") from e
        if not rows:
            break
        for r in rows:
            funding.append(
                {
                    "ts": int(r["fundingTime"]) // 1000,
                    "funding_rate": float(r["fundingRate"]),
                    "collect_cycle": 8,
                }
            )
        last_t = int(rows[-1]["fundingTime"])
        nxt = last_t + 1
        if nxt <= cursor:
            break
        cursor = nxt
        time.sleep(sleep_s)

    by_ts = {k["ts"]: k for k in klines}
    klines = [by_ts[k] for k in sorted(by_ts)]
    return {
        "symbol": sym,
        "mexc_symbol": to_mexc_symbol(sym),
        "klines_5m": klines,
        "funding": funding,
        "oi": [],
        "oi_known": False,
    }
