"""Candle payload for the paper dashboard chart (no live orders).

Reuses the public kline venues and URL shapes from ``market_data``
(MEXC contract → Binance USDT-M → OKX swap) and always labels ``source``.
Demo / seeded trades still get a chart when public candles are missing or
sit far from the paper entry.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from crypto_perp_bot.models import Candle

INTERVAL_SEC = 300  # 5-minute bars, same as the paper feed / harness
MIN_PUBLIC_BARS = 8
# If the paper entry is this far from the public range, the chart would hide
# the trade — fall back to candles drawn around the paper fill.
ALIGN_PAD = 0.18

SOURCE_LABELS = {
    "mexc_contract": "Public MEXC contract 5-minute candles",
    "mexc_contract_cache": "Public MEXC contract 5-minute candles (saved)",
    "binance_usdtm_futures": "Public Binance USDT-M 5-minute candles (stand-in)",
    "binance_fapi_cache": "Public Binance USDT-M 5-minute candles (saved)",
    "okx_usdtm_swap_proxy": "Public OKX USDT-M swap 5-minute candles (stand-in)",
    "okx_swap_cache": "Public OKX USDT-M swap 5-minute candles (saved)",
    "bundled_sample": "Bundled sample 5-minute candles (offline)",
    "demo_synthetic": "Demo candles around this paper trade (not live market)",
    "synthetic_fallback": "Candles drawn around this paper trade — public feed unavailable",
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _parse_ts(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _floor_ts(ts: int, interval: int = INTERVAL_SEC) -> int:
    return int(ts) - (int(ts) % int(interval))


def source_label(source: str) -> str:
    if source in SOURCE_LABELS:
        return SOURCE_LABELS[source]
    if source.startswith("okx_usdtm_swap_prefetch"):
        return "Public OKX USDT-M swap 5-minute candles (saved)"
    if source.startswith("okx"):
        return "Public OKX USDT-M swap 5-minute candles"
    if "mexc" in source:
        return "Public MEXC contract 5-minute candles"
    if "binance" in source:
        return "Public Binance USDT-M 5-minute candles (stand-in)"
    return f"Candles ({source})"


def candles_to_rows(candles: list[Candle]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    seen: set[int] = set()
    for c in candles:
        t = _floor_ts(int(c.ts.timestamp()))
        if t in seen:
            continue
        seen.add(t)
        rows.append(
            {
                "time": t,
                "open": float(c.open),
                "high": float(c.high),
                "low": float(c.low),
                "close": float(c.close),
                "volume": float(c.volume),
            }
        )
    rows.sort(key=lambda r: r["time"])
    return rows


def _prices_align(rows: list[dict[str, Any]], *prices: float) -> bool:
    if not rows:
        return False
    lo = min(float(r["low"]) for r in rows)
    hi = max(float(r["high"]) for r in rows)
    if hi <= 0 or lo <= 0:
        return False
    mid = (lo + hi) / 2.0
    pad = max((hi - lo) * 2.0, abs(mid) * ALIGN_PAD)
    lo -= pad
    hi += pad
    wanted = [float(p) for p in prices if p is not None and float(p) > 0]
    if not wanted:
        return True
    return all(lo <= p <= hi for p in wanted)


def fetch_public_klines(symbol: str, *, days: float = 2.0) -> tuple[list[dict[str, Any]], str]:
    """Same venues / URL shapes as ``market_data.historical``, short window for the UI."""
    return _fetch_public_klines_fast(symbol, days=float(days))


def _http_get_json_once(url: str, *, timeout: float = 8.0) -> Any:
    import json
    import urllib.request

    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "crypto-perp-bot/0.1 (paper-dashboard; public market data)",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _symbol_mexc(symbol: str) -> str:
    s = symbol.upper().replace("-", "").replace("/", "")
    if "_" in s:
        return s
    if s.endswith("USDT"):
        return s[:-4] + "_USDT"
    return s


def _fetch_public_klines_fast(symbol: str, *, days: float) -> tuple[list[dict[str, Any]], str]:
    """One page each: MEXC contract → Binance USDT-M → OKX swap (same as market_data)."""
    import urllib.parse

    end = int(_utcnow().timestamp())
    start = int(end - max(float(days), 0.5) * 86400)
    errors: list[str] = []

    mexc_sym = urllib.parse.quote(_symbol_mexc(symbol))
    url = (
        f"https://api.mexc.com/api/v1/contract/kline/{mexc_sym}"
        f"?interval=Min5&start={start}&end={end}"
    )
    try:
        raw = _http_get_json_once(url)
        data = (raw or {}).get("data") or {}
        times = data.get("time") or []
        if times:
            opens = data.get("open") or []
            highs = data.get("high") or []
            lows = data.get("low") or []
            closes = data.get("close") or []
            vols = data.get("vol") or [0.0] * len(times)
            candles = [
                Candle(
                    symbol=symbol,
                    ts=datetime.fromtimestamp(int(t), tz=timezone.utc),
                    open=float(opens[i]),
                    high=float(highs[i]),
                    low=float(lows[i]),
                    close=float(closes[i]),
                    volume=float(vols[i]),
                )
                for i, t in enumerate(times)
            ]
            rows = candles_to_rows(candles)
            if len(rows) >= MIN_PUBLIC_BARS:
                return rows, "mexc_contract"
        errors.append("mexc: empty")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"mexc: {exc}")

    sym = symbol.upper().replace("_", "")
    q = urllib.parse.urlencode(
        {
            "symbol": sym,
            "interval": "5m",
            "startTime": start * 1000,
            "limit": 1500,
        }
    )
    for base, label in (
        ("https://fapi.binance.com/fapi/v1/klines", "binance_usdtm_futures"),
        ("https://data-api.binance.vision/fapi/v1/klines", "binance_usdtm_futures"),
    ):
        try:
            raw_rows = _http_get_json_once(f"{base}?{q}")
            candles = [
                Candle(
                    symbol=symbol,
                    ts=datetime.fromtimestamp(int(row[0]) / 1000.0, tz=timezone.utc),
                    open=float(row[1]),
                    high=float(row[2]),
                    low=float(row[3]),
                    close=float(row[4]),
                    volume=float(row[5]),
                )
                for row in (raw_rows or [])
            ]
            rows = candles_to_rows(candles)
            if len(rows) >= MIN_PUBLIC_BARS:
                return rows, label
            errors.append(f"{label}: empty")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{label}: {exc}")

    inst = urllib.parse.quote(
        f"{sym[:-4]}-USDT-SWAP" if sym.endswith("USDT") else f"{sym}-USDT-SWAP"
    )
    url = f"https://www.okx.com/api/v5/market/history-candles?instId={inst}&bar=5m&limit=300"
    try:
        raw = _http_get_json_once(url)
        candles = [
            Candle(
                symbol=symbol,
                ts=datetime.fromtimestamp(int(row[0]) / 1000.0, tz=timezone.utc),
                open=float(row[1]),
                high=float(row[2]),
                low=float(row[3]),
                close=float(row[4]),
                volume=float(row[5]),
            )
            for row in ((raw or {}).get("data") or [])
        ]
        rows = candles_to_rows(candles)
        if len(rows) >= MIN_PUBLIC_BARS:
            return rows, "okx_usdtm_swap_proxy"
        errors.append("okx: empty")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"okx: {exc}")

    raise RuntimeError(f"fast public klines failed: {errors}")


def load_bundled_sample(symbol: str) -> Optional[tuple[list[dict[str, Any]], str]]:
    """Tiny git-tracked fixture (see data/raw/sample_*.json)."""
    root = Path(__file__).resolve().parents[3]
    path = root / "data" / "raw" / f"sample_{symbol.upper()}_5m.json"
    if not path.exists():
        return None
    try:
        import json

        raw = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    candles: list[Candle] = []
    for row in raw.get("candles") or []:
        ts = int(row["ts"])
        candles.append(
            Candle(
                symbol=symbol,
                ts=datetime.fromtimestamp(ts, tz=timezone.utc),
                open=float(row["o"]),
                high=float(row["h"]),
                low=float(row["l"]),
                close=float(row["c"]),
                volume=float(row.get("v") or 0.0),
            )
        )
    rows = candles_to_rows(candles)
    if len(rows) < MIN_PUBLIC_BARS:
        return None
    return rows, str(raw.get("source") or "bundled_sample")


def build_synthetic_candles(
    *,
    symbol: str,
    entry: float,
    end_price: float,
    start_ts: int,
    end_ts: int,
    entry_ts: int,
    seed: str = "",
) -> list[dict[str, Any]]:
    """Deterministic 5m walk that hits entry and finishes near end_price."""
    start_ts = _floor_ts(start_ts)
    end_ts = max(_floor_ts(end_ts), start_ts + INTERVAL_SEC)
    entry_ts = _floor_ts(entry_ts)
    n = max(24, int((end_ts - start_ts) / INTERVAL_SEC) + 1)
    n = min(n, 400)
    rng = random.Random(f"{symbol}|{entry}|{end_price}|{seed}")
    start_px = float(entry) * (1.0 - rng.uniform(0.002, 0.008))
    end_px = float(end_price) if end_price > 0 else float(entry)
    vol = max(abs(entry) * 0.0012, 1e-8)
    rows: list[dict[str, Any]] = []
    price = start_px
    for i in range(n):
        t = start_ts + i * INTERVAL_SEC
        frac = i / max(n - 1, 1)
        # Guide toward entry until the entry bar, then toward the finish.
        if t <= entry_ts:
            span = max((entry_ts - start_ts) / INTERVAL_SEC, 1)
            guide = start_px + (float(entry) - start_px) * ((t - start_ts) / INTERVAL_SEC / span)
        else:
            span = max((end_ts - entry_ts) / INTERVAL_SEC, 1)
            guide = float(entry) + (end_px - float(entry)) * ((t - entry_ts) / INTERVAL_SEC / span)
        noise = rng.gauss(0.0, vol)
        o = price
        c = guide + noise
        if t == entry_ts:
            c = float(entry)
        hi = max(o, c) + abs(rng.gauss(0.0, vol * 0.45))
        lo = min(o, c) - abs(rng.gauss(0.0, vol * 0.45))
        # Keep entry visible on its bar.
        if t == entry_ts:
            hi = max(hi, float(entry))
            lo = min(lo, float(entry))
        rows.append(
            {
                "time": t,
                "open": float(o),
                "high": float(hi),
                "low": float(lo),
                "close": float(c),
                "volume": abs(rng.gauss(100.0, 20.0)),
            }
        )
        price = c
    if rows:
        rows[-1]["close"] = float(end_px)
        rows[-1]["high"] = max(rows[-1]["high"], float(end_px), float(rows[-1]["open"]))
        rows[-1]["low"] = min(rows[-1]["low"], float(end_px), float(rows[-1]["open"]))
    return rows


def _window_days(opened: Optional[datetime], closed: Optional[datetime], now: datetime) -> float:
    t0 = opened or (closed - timedelta(hours=8) if closed else now - timedelta(days=1))
    t1 = now if closed is None else max(closed, now)
    span = max((t1 - t0).total_seconds() / 86400.0, 0.25)
    return min(7.0, max(1.5, span + 0.75))


def resolve_klines_for_trade(
    symbol: str,
    *,
    entry: float,
    end_price: float,
    opened_at: Optional[datetime],
    closed_at: Optional[datetime],
    demo: bool = False,
    public_fetch=None,
) -> tuple[list[dict[str, Any]], str]:
    if public_fetch is None:
        public_fetch = fetch_public_klines
    now = _utcnow()
    opened = opened_at or (closed_at - timedelta(hours=3) if closed_at else now - timedelta(hours=6))
    finish = closed_at or now
    days = _window_days(opened, closed_at, now)
    notes: list[str] = []

    try:
        rows, source = public_fetch(symbol, days=days)
        if _prices_align(rows, entry, end_price):
            return rows, source
        notes.append("public_prices_far_from_paper_entry")
    except Exception as exc:  # noqa: BLE001
        notes.append(f"public_fail: {exc}")

    sample = load_bundled_sample(symbol)
    if sample is not None:
        rows, source = sample
        if _prices_align(rows, entry, end_price):
            return rows, "bundled_sample" if source == "mexc_contract" else source

    start_ts = _floor_ts(int((opened - timedelta(hours=4)).timestamp()))
    end_ts = _floor_ts(int((finish + timedelta(minutes=20)).timestamp()))
    entry_ts = _floor_ts(int(opened.timestamp()))
    rows = build_synthetic_candles(
        symbol=symbol,
        entry=float(entry),
        end_price=float(end_price),
        start_ts=start_ts,
        end_ts=end_ts,
        entry_ts=entry_ts,
        seed="demo" if demo else "paper",
    )
    _ = notes
    return rows, "demo_synthetic" if demo else "synthetic_fallback"


def _trade_pnl(side: str, entry: float, last: float, size: float) -> float:
    if side == "short":
        return (float(entry) - float(last)) * float(size)
    return (float(last) - float(entry)) * float(size)


def resolve_open_trade(bot: Any, symbol: str) -> Optional[dict[str, Any]]:
    symbol = (symbol or "").upper()
    for row in bot.status().get("open_positions") or []:
        if str(row.get("symbol") or "").upper() == symbol:
            return row
    return None


def resolve_closed_trade(
    bot: Any,
    *,
    symbol: str | None = None,
    trade_id: int | None = None,
    closed_at: str | None = None,
) -> Optional[dict[str, Any]]:
    fills = bot.store.list_closed_trades(n=50)
    if trade_id is not None:
        for row in fills:
            if int(row.get("id") or -1) == int(trade_id):
                return row
        return None
    symbol_u = (symbol or "").upper()
    if closed_at:
        for row in fills:
            if symbol_u and str(row.get("symbol") or "").upper() != symbol_u:
                continue
            if str(row.get("closed_at") or "") == closed_at:
                return row
    if symbol_u:
        for row in fills:
            if str(row.get("symbol") or "").upper() == symbol_u:
                return row
    return fills[0] if fills else None


def build_chart_payload(
    bot: Any,
    *,
    symbol: str,
    kind: str = "open",
    trade_id: int | None = None,
    closed_at: str | None = None,
    public_fetch=None,
) -> dict[str, Any]:
    """Return candles + entry/current/P&L overlay for one paper trade."""
    if public_fetch is None:
        public_fetch = fetch_public_klines
    kind = (kind or "open").lower().strip()
    symbol = (symbol or "").upper().strip()
    if kind not in ("open", "closed"):
        return {"error": "Use open or recent (closed) paper trades only.", "paper": True}

    if kind == "open":
        if not symbol:
            opens = bot.status().get("open_positions") or []
            if opens:
                symbol = str(opens[0].get("symbol") or "").upper()
        trade = resolve_open_trade(bot, symbol)
        if not trade:
            return {"error": "No open paper trade for that coin.", "paper": True, "symbol": symbol}
        side = str(trade.get("side") or "long").lower()
        entry = float(trade.get("entry") or 0.0)
        size = float(trade.get("size") or 0.0)
        current = float(trade.get("mark") or entry)
        pnl = float(trade.get("upnl") or _trade_pnl(side, entry, current, size))
        opened = _parse_ts(trade.get("opened_at"))
        closed = None
        exit_px: Optional[float] = None
        demo = bool((trade.get("live") or {}).get("demo")) if isinstance(trade.get("live"), dict) else False
        # seed_demo tags the stored row; status() summary may omit live — check store
        if not demo:
            for raw in bot.store.list_open_positions():
                if str(raw.get("symbol") or "").upper() == symbol:
                    live = raw.get("live") or {}
                    demo = bool(live.get("demo") or (raw.get("meta") or {}).get("demo"))
                    if opened is None:
                        opened = _parse_ts(raw.get("opened_at"))
                    break
    else:
        trade = resolve_closed_trade(
            bot, symbol=symbol or None, trade_id=trade_id, closed_at=closed_at
        )
        if not trade:
            return {"error": "No recent paper fill to chart.", "paper": True, "symbol": symbol}
        symbol = str(trade.get("symbol") or symbol).upper()
        side = str(trade.get("side") or "long").lower()
        entry = float(trade.get("entry") or 0.0)
        exit_px = float(trade.get("exit") or entry)
        current = exit_px
        size = float(trade.get("size") or 0.0)
        pnl = float(trade.get("pnl") or 0.0)
        closed = _parse_ts(trade.get("closed_at"))
        meta = trade.get("meta") or {}
        opened = _parse_ts(meta.get("opened_at"))
        demo = bool(meta.get("demo"))
        if opened is None and closed is not None:
            opened = closed - timedelta(hours=3)

    if opened is None:
        opened = _utcnow() - timedelta(hours=4)

    rows, source = resolve_klines_for_trade(
        symbol,
        entry=entry,
        end_price=current,
        opened_at=opened,
        closed_at=closed,
        demo=demo,
        public_fetch=public_fetch,
    )
    last_close = float(rows[-1]["close"]) if rows else current
    # Prefer the paper mark / exit for "now" so P&amp;L matches the trade list.
    now_price = current if current > 0 else last_close
    entry_time = _floor_ts(int(opened.timestamp()))
    if rows:
        times = [int(r["time"]) for r in rows]
        if entry_time < times[0]:
            entry_time = times[0]
        if entry_time > times[-1]:
            entry_time = times[-1]
    marker_shape = "arrowUp" if side == "long" else "arrowDown"
    marker_pos = "belowBar" if side == "long" else "aboveBar"
    payload = {
        "paper": True,
        "live_locked": True,
        "symbol": symbol,
        "kind": kind,
        "side": side,
        "entry": round(float(entry), 6),
        "exit": None if exit_px is None else round(float(exit_px), 6),
        "current_price": round(float(now_price), 6),
        "pnl": round(float(pnl), 4),
        "size": round(float(size), 8),
        "opened_at": opened.isoformat() if opened else None,
        "closed_at": closed.isoformat() if closed else None,
        "interval": "5m",
        "source": source,
        "source_label": source_label(source),
        "candles": rows,
        "markers": [
            {
                "time": entry_time,
                "position": marker_pos,
                "shape": marker_shape,
                "color": "#5ec8ff",
                "text": "Entry",
            }
        ],
        "entry_line": round(float(entry), 6),
        "current_line": round(float(now_price), 6),
        "trade_id": trade.get("id") if kind == "closed" else trade.get("position_id"),
    }
    return payload


def parse_chart_query(qs: dict[str, list[str]]) -> dict[str, Any]:
    def _one(key: str, default: str = "") -> str:
        vals = qs.get(key) or []
        return str(vals[0] if vals else default)

    trade_id_raw = _one("id") or _one("trade_id")
    trade_id: Optional[int]
    try:
        trade_id = int(trade_id_raw) if trade_id_raw else None
    except ValueError:
        trade_id = None
    return {
        "symbol": _one("symbol").upper(),
        "kind": (_one("kind", "open") or "open").lower(),
        "trade_id": trade_id,
        "closed_at": _one("closed_at") or None,
    }
