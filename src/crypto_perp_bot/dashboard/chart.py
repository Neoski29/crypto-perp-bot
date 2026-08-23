"""Candle payload for the dashboard chart (paper on Mac, live on the phone).

Reuses the public kline venues and URL shapes from ``market_data``
(MEXC contract → Binance USDT-M → OKX swap) and always labels ``source``.
Demo / seeded paper trades still get a chart when public candles are missing
or sit far from the fill. Live fills use the same public 5m feed around
entry → exit (or open → now).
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
# Default phone view: about 1.0–1.5 days around entry→exit, not the full series.
VISIBLE_MIN_SEC = 86400
VISIBLE_MAX_SEC = int(1.5 * 86400)
VISIBLE_SIDE_PAD_SEC = 3 * 3600

# MEXC contract order side: 1 open long, 2 close short, 3 open short, 4 close long.
_SIDE_LONG = frozenset(
    {"1", "4", "buy", "long", "open_long", "openlong", "close_long", "closelong"}
)
_SIDE_SHORT = frozenset(
    {"2", "3", "sell", "short", "open_short", "openshort", "close_short", "closeshort"}
)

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
    "demo_synthetic_live": "Candles drawn around this live trade (public feed unavailable)",
    "synthetic_fallback_live": "Candles drawn around this live trade — public feed unavailable",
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


def normalize_side(side: Any) -> str:
    """Map MEXC 1/2/3/4 and buy/sell/long/short to long (Buy) or short (Sell)."""
    s = str(side if side is not None else "").strip().lower()
    if s in _SIDE_LONG:
        return "long"
    if s in _SIDE_SHORT:
        return "short"
    return "long"


def trade_visible_range(
    opened: Optional[datetime],
    closed: Optional[datetime],
    now: Optional[datetime] = None,
) -> tuple[int, int]:
    """Unix seconds for a ~1.0–1.5 day window around entry→exit (or open→now)."""
    now = now or _utcnow()
    t0 = opened or (closed - timedelta(hours=2) if closed else now - timedelta(hours=6))
    t1 = closed or now
    if t1 < t0:
        t0, t1 = t1, t0
    span = max((t1 - t0).total_seconds(), float(INTERVAL_SEC))
    if span + 2 * VISIBLE_SIDE_PAD_SEC <= VISIBLE_MAX_SEC:
        target = max(VISIBLE_MIN_SEC, min(VISIBLE_MAX_SEC, span + 12 * 3600))
        extra = max(target - span, 2 * VISIBLE_SIDE_PAD_SEC)
    else:
        extra = 2 * VISIBLE_SIDE_PAD_SEC
    before = extra * 0.5
    after = extra * 0.5
    return int(t0.timestamp() - before), int(t1.timestamp() + after)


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


def fetch_public_klines(
    symbol: str, *, days: float = 2.0, end_ts: int | None = None
) -> tuple[list[dict[str, Any]], str]:
    """Same venues / URL shapes as ``market_data.historical``, short window for the UI."""
    return _fetch_public_klines_fast(symbol, days=float(days), end_ts=end_ts)


def _http_get_json_once(url: str, *, timeout: float = 8.0) -> Any:
    import json
    import urllib.request

    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "crypto-perp-bot/0.1 (h8b-dashboard; public market data)",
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


def _call_public_fetch(
    public_fetch, symbol: str, *, days: float, end_ts: int
) -> tuple[list[dict[str, Any]], str]:
    try:
        return public_fetch(symbol, days=days, end_ts=end_ts)
    except TypeError:
        return public_fetch(symbol, days=days)


def _fetch_public_klines_fast(
    symbol: str, *, days: float, end_ts: int | None = None
) -> tuple[list[dict[str, Any]], str]:
    """One page each: MEXC contract → Binance USDT-M → OKX swap (same as market_data)."""
    import urllib.parse

    end = int(end_ts) if end_ts else int(_utcnow().timestamp())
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
    exit_ts: int | None = None,
    seed: str = "",
) -> list[dict[str, Any]]:
    """Deterministic 5m walk that hits entry and the exit (or finish) price."""
    start_ts = _floor_ts(start_ts)
    end_ts = max(_floor_ts(end_ts), start_ts + INTERVAL_SEC)
    entry_ts = _floor_ts(entry_ts)
    exit_ts = _floor_ts(exit_ts) if exit_ts is not None else None
    if exit_ts is not None:
        exit_ts = min(max(exit_ts, start_ts), end_ts)
        if exit_ts <= entry_ts:
            exit_ts = min(entry_ts + INTERVAL_SEC, end_ts)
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
        if exit_ts is not None and t == exit_ts:
            c = float(end_px)
        hi = max(o, c) + abs(rng.gauss(0.0, vol * 0.45))
        lo = min(o, c) - abs(rng.gauss(0.0, vol * 0.45))
        if t == entry_ts:
            hi = max(hi, float(entry))
            lo = min(lo, float(entry))
        if exit_ts is not None and t == exit_ts:
            hi = max(hi, float(end_px))
            lo = min(lo, float(end_px))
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
    if rows and exit_ts is None:
        rows[-1]["close"] = float(end_px)
        rows[-1]["high"] = max(rows[-1]["high"], float(end_px), float(rows[-1]["open"]))
        rows[-1]["low"] = min(rows[-1]["low"], float(end_px), float(rows[-1]["open"]))
    return rows


def _window_days(opened: Optional[datetime], closed: Optional[datetime], now: datetime) -> float:
    vis_from, vis_to = trade_visible_range(opened, closed, now)
    span = max((vis_to - vis_from) / 86400.0, 0.5)
    return min(7.0, max(2.0, span + 0.5))


def resolve_klines_for_trade(
    symbol: str,
    *,
    entry: float,
    end_price: float,
    opened_at: Optional[datetime],
    closed_at: Optional[datetime],
    demo: bool = False,
    live: bool = False,
    public_fetch=None,
) -> tuple[list[dict[str, Any]], str]:
    if public_fetch is None:
        public_fetch = fetch_public_klines
    now = _utcnow()
    opened = opened_at or (closed_at - timedelta(hours=3) if closed_at else now - timedelta(hours=6))
    finish = closed_at or now
    days = _window_days(opened, closed_at, now)
    vis_from, vis_to = trade_visible_range(opened, closed_at, now)
    end_ts = vis_to + INTERVAL_SEC * 6
    if closed_at is None:
        end_ts = max(end_ts, int(now.timestamp()))
    notes: list[str] = []

    try:
        rows, source = _call_public_fetch(public_fetch, symbol, days=days, end_ts=end_ts)
        if _prices_align(rows, entry, end_price):
            return rows, source
        notes.append("public_prices_far_from_entry")
    except Exception as exc:  # noqa: BLE001
        notes.append(f"public_fail: {exc}")

    sample = load_bundled_sample(symbol)
    if sample is not None:
        rows, source = sample
        if _prices_align(rows, entry, end_price):
            return rows, "bundled_sample" if source == "mexc_contract" else source

    start_ts = _floor_ts(min(int((opened - timedelta(hours=4)).timestamp()), vis_from))
    end_ts = _floor_ts(max(int((finish + timedelta(minutes=20)).timestamp()), vis_to))
    entry_ts = _floor_ts(int(opened.timestamp()))
    exit_ts = _floor_ts(int(closed_at.timestamp())) if closed_at is not None else None
    rows = build_synthetic_candles(
        symbol=symbol,
        entry=float(entry),
        end_price=float(end_price),
        start_ts=start_ts,
        end_ts=end_ts,
        entry_ts=entry_ts,
        exit_ts=exit_ts,
        seed="demo" if demo else "paper",
    )
    _ = notes
    if live:
        return rows, "demo_synthetic_live" if demo else "synthetic_fallback_live"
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
        side = normalize_side(trade.get("side"))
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
        side = normalize_side(trade.get("side"))
        entry = float(trade.get("entry") or 0.0)
        exit_px = float(trade.get("exit") or entry)
        current = exit_px
        size = float(trade.get("size") or 0.0)
        pnl = float(trade.get("pnl") or 0.0)
        meta = trade.get("meta") or {}
        closed = (
            _parse_ts(trade.get("closed_at"))
            or _parse_ts(meta.get("exited_at"))
            or _parse_ts(meta.get("closed_at"))
        )
        opened = _parse_ts(meta.get("opened_at"))
        demo = bool(meta.get("demo"))
        if opened is None and closed is not None:
            opened = closed - timedelta(hours=2)
        if closed is None and opened is not None:
            closed = opened + timedelta(hours=2)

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
    now_price = current if current > 0 else last_close
    entry_time = _clamp_bar_time(_floor_ts(int(opened.timestamp())), rows)
    markers = [
        {
            "time": entry_time,
            "position": "belowBar" if side == "long" else "aboveBar",
            "shape": "arrowUp" if side == "long" else "arrowDown",
            "color": "#5ec8ff",
            "text": "Entry",
        }
    ]
    exit_line = None
    exit_time = None
    if kind == "closed" and exit_px is not None and exit_px > 0:
        if closed is None:
            closed = opened + timedelta(hours=2)
        exit_time = _clamp_bar_time(_floor_ts(int(closed.timestamp())), rows)
        if exit_time == entry_time and rows:
            later = [int(r["time"]) for r in rows if int(r["time"]) > entry_time]
            if later:
                exit_time = later[min(3, len(later) - 1)]
        markers.append(
            {
                "time": exit_time,
                "position": "aboveBar" if side == "long" else "belowBar",
                "shape": "arrowDown" if side == "long" else "arrowUp",
                "color": "#ff7a59",
                "text": "Exit",
            }
        )
        exit_line = round(float(exit_px), 6)
    vis_from, vis_to = trade_visible_range(opened, closed)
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
        "markers": markers,
        "entry_line": round(float(entry), 6),
        "exit_line": exit_line,
        "current_line": round(float(now_price), 6),
        "exit_time": exit_time,
        "trade_id": trade.get("id") if kind == "closed" else trade.get("position_id"),
        "visible_from": vis_from,
        "visible_to": vis_to,
    }
    return payload


def _clamp_bar_time(ts: int, rows: list[dict[str, Any]]) -> int:
    if not rows:
        return int(ts)
    times = [int(r["time"]) for r in rows]
    if ts <= times[0]:
        return times[0]
    if ts >= times[-1]:
        return times[-1]
    chosen = times[0]
    for t in times:
        if t <= ts:
            chosen = t
        else:
            break
    return chosen


def _ids_match(left: Any, right: Any) -> bool:
    if left is None or right is None or str(left) == "":
        return False
    return str(left) == str(right)


def _as_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def resolve_live_open(opens: list[dict[str, Any]], symbol: str) -> Optional[dict[str, Any]]:
    symbol = (symbol or "").upper()
    for row in opens or []:
        if str(row.get("symbol") or "").upper() == symbol:
            return row
    return None


def resolve_live_closed(
    fills: list[dict[str, Any]],
    *,
    symbol: str | None = None,
    trade_id: Any = None,
    closed_at: str | None = None,
) -> Optional[dict[str, Any]]:
    rows = list(fills or [])
    if trade_id is not None and str(trade_id) != "":
        for row in rows:
            if _ids_match(row.get("id"), trade_id):
                return row
        return None
    symbol_u = (symbol or "").upper()
    if closed_at:
        for row in rows:
            if symbol_u and str(row.get("symbol") or "").upper() != symbol_u:
                continue
            if str(row.get("closed_at") or "") == closed_at:
                return row
    if symbol_u:
        for row in rows:
            if str(row.get("symbol") or "").upper() == symbol_u:
                return row
    return rows[0] if rows else None


def _overlay_payload(
    *,
    symbol: str,
    kind: str,
    side: str,
    entry: float,
    current: float,
    pnl: float,
    size: float,
    opened: Optional[datetime],
    closed: Optional[datetime],
    exit_px: Optional[float],
    rows: list[dict[str, Any]],
    source: str,
    trade_id: Any,
    live: bool,
) -> dict[str, Any]:
    last_close = float(rows[-1]["close"]) if rows else current
    now_price = current if current > 0 else last_close
    if opened is None:
        opened = _utcnow() - timedelta(hours=4)
    entry_time = _clamp_bar_time(_floor_ts(int(opened.timestamp())), rows)
    markers = [
        {
            "time": entry_time,
            "position": "belowBar" if side == "long" else "aboveBar",
            "shape": "arrowUp" if side == "long" else "arrowDown",
            "color": "#5ec8ff",
            "text": "Entry",
        }
    ]
    exit_line = None
    exit_time = None
    if kind == "closed" and exit_px is not None and exit_px > 0:
        if closed is None:
            closed = opened + timedelta(hours=2)
        exit_time = _clamp_bar_time(_floor_ts(int(closed.timestamp())), rows)
        if exit_time == entry_time and rows:
            later = [int(r["time"]) for r in rows if int(r["time"]) > entry_time]
            if later:
                exit_time = later[min(3, len(later) - 1)]
        markers.append(
            {
                "time": exit_time,
                "position": "aboveBar" if side == "long" else "belowBar",
                "shape": "arrowDown" if side == "long" else "arrowUp",
                "color": "#ff7a59",
                "text": "Exit",
            }
        )
        exit_line = round(float(exit_px), 6)
    vis_from, vis_to = trade_visible_range(opened, closed)
    return {
        "paper": not live,
        "live_only": live,
        "live_locked": not live,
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
        "markers": markers,
        "entry_line": round(float(entry), 6),
        "exit_line": exit_line,
        "current_line": round(float(now_price), 6),
        "exit_time": exit_time,
        "trade_id": trade_id,
        "visible_from": vis_from,
        "visible_to": vis_to,
    }


def build_live_chart_payload(
    *,
    open_trades: list[dict[str, Any]] | None = None,
    recent_fills: list[dict[str, Any]] | None = None,
    symbol: str = "",
    kind: str = "open",
    trade_id: Any = None,
    closed_at: str | None = None,
    entry: float | None = None,
    exit_px: float | None = None,
    opened_at: str | None = None,
    public_fetch=None,
) -> dict[str, Any]:
    """Return candles + entry/exit overlay for one live MEXC trade."""
    if public_fetch is None:
        public_fetch = fetch_public_klines
    kind = (kind or "open").lower().strip()
    symbol = (symbol or "").upper().strip()
    opens = list(open_trades or [])
    fills = list(recent_fills or [])
    if kind not in ("open", "closed"):
        return {"error": "Use an open trade or a recent fill.", "paper": False, "live_only": True}

    if kind == "open":
        if not symbol:
            if opens:
                symbol = str(opens[0].get("symbol") or "").upper()
        trade = resolve_live_open(opens, symbol)
        if not trade:
            return {"error": "No open live trade for that coin.", "paper": False, "live_only": True, "symbol": symbol}
        side = normalize_side(trade.get("side"))
        entry_px = float(trade.get("entry") or 0.0)
        size = float(trade.get("size") or 0.0)
        current = float(trade.get("mark") or entry_px)
        pnl = float(trade.get("upnl") or _trade_pnl(side, entry_px, current, size))
        opened = _parse_ts(trade.get("opened_at"))
        closed = None
        exit_price: Optional[float] = None
        tid = trade.get("id") or trade.get("position_id")
    else:
        trade = resolve_live_closed(
            fills, symbol=symbol or None, trade_id=trade_id, closed_at=closed_at
        )
        if trade is None and (entry or exit_px or opened_at or closed_at):
            trade = {
                "symbol": symbol,
                "side": "long",
                "entry": entry,
                "exit": exit_px if exit_px is not None else entry,
                "opened_at": opened_at,
                "closed_at": closed_at,
                "pnl": 0.0,
                "size": 0.0,
                "id": trade_id,
            }
        if not trade:
            return {"error": "No recent live fill to chart.", "paper": False, "live_only": True, "symbol": symbol}
        symbol = str(trade.get("symbol") or symbol).upper()
        side = normalize_side(trade.get("side"))
        entry_px = float(
            trade.get("entry")
            if trade.get("entry") not in (None, "")
            else (entry if entry is not None else trade.get("price") or 0.0)
        )
        exit_price = float(
            trade.get("exit")
            if trade.get("exit") not in (None, "")
            else (exit_px if exit_px is not None else trade.get("price") or entry_px)
        )
        current = exit_price
        size = float(trade.get("size") or trade.get("amount") or 0.0)
        pnl = float(trade.get("pnl") or 0.0)
        closed = (
            _parse_ts(trade.get("closed_at"))
            or _parse_ts(closed_at)
            or _parse_ts((trade.get("meta") or {}).get("exited_at"))
        )
        opened = (
            _parse_ts(trade.get("opened_at"))
            or _parse_ts(opened_at)
            or _parse_ts((trade.get("meta") or {}).get("opened_at"))
        )
        tid = trade.get("id") if trade.get("id") is not None else trade_id
        if opened is None and closed is not None:
            opened = closed - timedelta(hours=2)
        if closed is None and opened is not None:
            closed = opened + timedelta(hours=2)

    if opened is None:
        opened = _utcnow() - timedelta(hours=4)

    rows, source = resolve_klines_for_trade(
        symbol,
        entry=entry_px,
        end_price=current,
        opened_at=opened,
        closed_at=closed,
        demo=False,
        live=True,
        public_fetch=public_fetch,
    )
    return _overlay_payload(
        symbol=symbol,
        kind=kind,
        side=side,
        entry=entry_px,
        current=current,
        pnl=pnl,
        size=size,
        opened=opened,
        closed=closed,
        exit_px=exit_price,
        rows=rows,
        source=source,
        trade_id=tid,
        live=True,
    )


def parse_chart_query(qs: dict[str, list[str]]) -> dict[str, Any]:
    def _one(key: str, default: str = "") -> str:
        vals = qs.get(key) or []
        return str(vals[0] if vals else default)

    trade_id_raw = _one("id") or _one("trade_id")
    trade_id: Any
    if not trade_id_raw:
        trade_id = None
    else:
        try:
            trade_id = int(trade_id_raw)
        except ValueError:
            trade_id = trade_id_raw
    return {
        "symbol": _one("symbol").upper(),
        "kind": (_one("kind", "open") or "open").lower(),
        "trade_id": trade_id,
        "closed_at": _one("closed_at") or None,
        "opened_at": _one("opened_at") or None,
        "entry": _as_float(_one("entry")),
        "exit": _as_float(_one("exit")),
    }
