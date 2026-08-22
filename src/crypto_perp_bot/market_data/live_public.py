"""Unauthenticated public 5m klines + book for live paper (no trading keys)."""

from __future__ import annotations

import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional

from crypto_perp_bot.market_data.historical import FundingStamp, _http_get_json, _ts_to_dt
from crypto_perp_bot.models import Candle, OrderBookSnapshot

DEFAULT_DEPTH_USD = 250_000.0
SYMBOL = "BTCUSDT"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _get(url: str, timeout: float = 15.0) -> Any:
    return _http_get_json(url, timeout=timeout, retries=4)


def _is_closed_5m(open_ts: datetime, now: Optional[datetime] = None) -> bool:
    now = now or _utcnow()
    return (now - open_ts).total_seconds() >= 300 - 0.5


@dataclass
class LivePublicSnapshot:
    symbol: str
    venue: str
    venue_label: str
    candles_5m: list[Candle]
    book: OrderBookSnapshot
    funding: list[FundingStamp]
    last_closed_ts: Optional[datetime]
    fetched_at: datetime
    notes: list[str]


def _fetch_binance_usdm(symbol: str, limit: int) -> LivePublicSnapshot:
    sym = symbol.upper().replace("_", "")
    q = urllib.parse.quote(sym)
    notes: list[str] = []
    kline_urls = [
        f"https://fapi.binance.com/fapi/v1/klines?symbol={q}&interval=5m&limit={int(limit)}",
        f"https://data-api.binance.vision/fapi/v1/klines?symbol={q}&interval=5m&limit={int(limit)}",
    ]
    rows = None
    last_err: Optional[Exception] = None
    for url in kline_urls:
        try:
            rows = _get(url)
            break
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            notes.append(f"binance_klines_fail:{exc!r}")
    if not rows:
        raise RuntimeError(f"Binance USDM klines failed: {last_err}")

    now = _utcnow()
    candles: list[Candle] = []
    for row in rows:
        ts = _ts_to_dt(row[0])
        if not _is_closed_5m(ts, now):
            continue
        candles.append(
            Candle(
                symbol=sym,
                ts=ts,
                open=float(row[1]),
                high=float(row[2]),
                low=float(row[3]),
                close=float(row[4]),
                volume=float(row[5]),
            )
        )
    if len(candles) < 20:
        raise RuntimeError("Binance USDM returned too few closed 5m bars")

    bid = ask = None
    try:
        tk = _get(f"https://fapi.binance.com/fapi/v1/ticker/bookTicker?symbol={q}")
        bid = float(tk["bidPrice"])
        ask = float(tk["askPrice"])
    except Exception as exc:  # noqa: BLE001
        notes.append(f"bookTicker_fail:{exc!r}")
        last = candles[-1].close
        bid = last * (1 - 0.000075)
        ask = last * (1 + 0.000075)

    funding: list[FundingStamp] = []
    last_rate = 0.0
    try:
        fr = _get(f"https://fapi.binance.com/fapi/v1/fundingRate?symbol={q}&limit=30")
        for row in fr or []:
            funding.append(
                FundingStamp(ts=_ts_to_dt(row["fundingTime"]), rate=float(row["fundingRate"]))
            )
        if funding:
            last_rate = float(funding[-1].rate)
    except Exception as exc:  # noqa: BLE001
        notes.append(f"fundingRate_fail:{exc!r}")

    last_ts = candles[-1].ts
    book = OrderBookSnapshot(
        symbol=sym,
        bid=float(bid),
        ask=float(ask),
        bid_depth_10bps_usd=DEFAULT_DEPTH_USD,
        ask_depth_10bps_usd=DEFAULT_DEPTH_USD,
        volume_24h_usd=1.0,
        funding_rate=last_rate,
        ts=last_ts,
    )
    return LivePublicSnapshot(
        symbol=sym,
        venue="binance_usdm",
        venue_label="Binance USDM public 5m (BTCUSDT.P)",
        candles_5m=candles,
        book=book,
        funding=sorted(funding, key=lambda s: s.ts),
        last_closed_ts=last_ts,
        fetched_at=now,
        notes=notes,
    )


def _fetch_okx_swap(symbol: str, limit: int) -> LivePublicSnapshot:
    inst = "BTC-USDT-SWAP"
    if symbol.upper().replace("_", "") == "ETHUSDT":
        inst = "ETH-USDT-SWAP"
    notes: list[str] = []
    raw = _get(
        "https://www.okx.com/api/v5/market/history-candles"
        f"?instId={urllib.parse.quote(inst)}&bar=5m&limit={int(min(limit, 300))}"
    )
    rows = (raw or {}).get("data") or []
    if not rows:
        raw = _get(
            "https://www.okx.com/api/v5/market/candles"
            f"?instId={urllib.parse.quote(inst)}&bar=5m&limit={int(min(limit, 300))}"
        )
        rows = (raw or {}).get("data") or []
    now = _utcnow()
    candles: list[Candle] = []
    for row in reversed(rows):
        ts = _ts_to_dt(row[0])
        if not _is_closed_5m(ts, now):
            continue
        candles.append(
            Candle(
                symbol=symbol.upper().replace("_", ""),
                ts=ts,
                open=float(row[1]),
                high=float(row[2]),
                low=float(row[3]),
                close=float(row[4]),
                volume=float(row[5]),
            )
        )
    if len(candles) < 20:
        raise RuntimeError("OKX swap returned too few closed 5m bars")

    bid = ask = None
    try:
        tk = _get(f"https://www.okx.com/api/v5/market/ticker?instId={urllib.parse.quote(inst)}")
        data = ((tk or {}).get("data") or [{}])[0]
        bid = float(data.get("bidPx") or 0.0)
        ask = float(data.get("askPx") or 0.0)
    except Exception as exc:  # noqa: BLE001
        notes.append(f"okx_ticker_fail:{exc!r}")
    if not bid or not ask:
        last = candles[-1].close
        bid = last * (1 - 0.000075)
        ask = last * (1 + 0.000075)

    funding: list[FundingStamp] = []
    last_rate = 0.0
    try:
        fr = _get(
            "https://www.okx.com/api/v5/public/funding-rate-history"
            f"?instId={urllib.parse.quote(inst)}&limit=30"
        )
        for row in (fr or {}).get("data") or []:
            funding.append(
                FundingStamp(
                    ts=_ts_to_dt(row.get("fundingTime") or row.get("ts")),
                    rate=float(row.get("realizedRate") or row.get("fundingRate") or 0.0),
                )
            )
        if funding:
            last_rate = float(funding[-1].rate)
    except Exception as exc:  # noqa: BLE001
        notes.append(f"okx_funding_fail:{exc!r}")

    last_ts = candles[-1].ts
    book = OrderBookSnapshot(
        symbol=symbol.upper().replace("_", ""),
        bid=float(bid),
        ask=float(ask),
        bid_depth_10bps_usd=DEFAULT_DEPTH_USD,
        ask_depth_10bps_usd=DEFAULT_DEPTH_USD,
        volume_24h_usd=1.0,
        funding_rate=last_rate,
        ts=last_ts,
    )
    return LivePublicSnapshot(
        symbol=symbol.upper().replace("_", ""),
        venue="okx_usdtm_swap",
        venue_label="OKX USDT-M swap public 5m (BTC-USDT-SWAP)",
        candles_5m=candles,
        book=book,
        funding=sorted(funding, key=lambda s: s.ts),
        last_closed_ts=last_ts,
        fetched_at=now,
        notes=notes,
    )


def fetch_live_public(
    symbol: str = SYMBOL,
    *,
    limit: int = 300,
    prefer: str = "binance",
) -> LivePublicSnapshot:
    """
    Closed 5m bars + public book. Unauthenticated only.
    Prefer Binance USDM; fall back to OKX. Always label the venue.
    """
    prefer = (prefer or "binance").lower()
    errors: list[str] = []
    order = ("binance", "okx") if prefer.startswith("binance") else ("okx", "binance")
    for venue in order:
        try:
            if venue == "binance":
                return _fetch_binance_usdm(symbol, limit)
            return _fetch_okx_swap(symbol, limit)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{venue}:{exc!r}")
    raise RuntimeError("public 5m feed failed: " + " | ".join(errors))
