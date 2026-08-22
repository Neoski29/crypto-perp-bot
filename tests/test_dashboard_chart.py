"""Paper dashboard click-to-chart: demo trades, labeled klines, no live routes."""

from __future__ import annotations

import json
import threading
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import pytest

from crypto_perp_bot.dashboard.chart import (
    build_chart_payload,
    build_synthetic_candles,
    fetch_public_klines,
    resolve_klines_for_trade,
    source_label,
)
from crypto_perp_bot.dashboard.server import _Handler, _INDEX_HTML, seed_demo


def _fake_public(entry: float, n: int = 40, t0: int = 1_700_000_000):
    def _fetch(symbol: str, *, days: float = 2.0):
        rows = []
        px = float(entry) * 0.997
        for i in range(n):
            o = px
            c = px * (1.0 + (0.0004 if i % 2 == 0 else -0.0003))
            rows.append(
                {
                    "time": t0 + i * 300,
                    "open": o,
                    "high": max(o, c) * 1.0004,
                    "low": min(o, c) * 0.9996,
                    "close": c,
                    "volume": 10.0,
                }
            )
            px = c
        return rows, "mexc_contract"

    return _fetch


@pytest.fixture
def paper_db(monkeypatch, tmp_path):
    monkeypatch.setenv("EXECUTION_MODE", "paper")
    monkeypatch.setenv("DB_PATH", str(tmp_path / "paper.db"))
    return tmp_path


def test_html_keeps_paper_controls_and_chart():
    html = _INDEX_HTML
    assert "Start demo paper" in html
    assert "Pause trading" in html
    assert "Exit all open trades" in html
    assert "Transfer profits to wallet" in html
    assert "disabled" in html
    assert "Coming when live is unlocked" in html
    assert "lightweight-charts" in html
    assert "Tap a trade to open its candle chart" in html
    assert "/api/chart" in html
    assert "place_order" not in html
    assert "LIVE LOCKED" in html


def test_synthetic_candles_hit_entry_and_finish():
    rows = build_synthetic_candles(
        symbol="BTCUSDT",
        entry=66_000.0,
        end_price=66_200.0,
        start_ts=1_700_000_000,
        end_ts=1_700_000_000 + 300 * 40,
        entry_ts=1_700_000_000 + 300 * 10,
        seed="demo",
    )
    assert len(rows) >= 24
    times = [r["time"] for r in rows]
    assert times == sorted(times)
    assert abs(rows[-1]["close"] - 66_200.0) < 1e-6
    entry_bar = next(r for r in rows if r["time"] == 1_700_000_000 + 300 * 10)
    assert entry_bar["low"] <= 66_000.0 <= entry_bar["high"]


def test_seeded_open_and_closed_charts(paper_db):
    seed_demo()
    from crypto_perp_bot.bot import PerpBot

    bot = PerpBot()
    assert bot.store.list_closed_trades(n=1)[0]["id"] >= 1
    opens = bot.status()["open_positions"]
    assert opens and opens[0]["symbol"] == "BTCUSDT"
    assert opens[0].get("opened_at")

    def _fail(symbol: str, *, days: float = 2.0):
        raise RuntimeError("offline on purpose")

    open_chart = build_chart_payload(
        bot, symbol="BTCUSDT", kind="open", public_fetch=_fail
    )
    assert open_chart.get("error") is None
    assert open_chart["paper"] is True
    assert open_chart["live_locked"] is True
    assert open_chart["symbol"] == "BTCUSDT"
    assert open_chart["kind"] == "open"
    assert open_chart["entry"] > 0
    assert open_chart["current_price"] > 0
    assert len(open_chart["candles"]) >= 24
    assert open_chart["source"] in ("demo_synthetic", "synthetic_fallback")
    assert "paper" in open_chart["source_label"].lower() or "demo" in open_chart["source_label"].lower()
    assert open_chart["markers"][0]["text"] == "Entry"
    assert open_chart["entry_line"] == pytest.approx(open_chart["entry"])

    fills = bot.store.list_closed_trades(n=10)
    closed = build_chart_payload(
        bot,
        symbol=fills[0]["symbol"],
        kind="closed",
        trade_id=int(fills[0]["id"]),
        public_fetch=_fail,
    )
    assert closed.get("error") is None
    assert closed["kind"] == "closed"
    assert closed["exit"] is not None
    assert closed["pnl"] == pytest.approx(float(fills[0]["pnl"]))
    assert len(closed["candles"]) >= 24
    assert closed["source"] == "demo_synthetic"


def test_public_klines_used_when_prices_align(paper_db):
    seed_demo()
    from crypto_perp_bot.bot import PerpBot

    bot = PerpBot()
    opens = bot.status()["open_positions"]
    entry = float(opens[0]["entry"])
    payload = build_chart_payload(
        bot,
        symbol="BTCUSDT",
        kind="open",
        public_fetch=_fake_public(entry),
    )
    assert payload["source"] == "mexc_contract"
    assert payload["source_label"] == source_label("mexc_contract")
    assert "MEXC" in payload["source_label"]
    assert len(payload["candles"]) == 40


def test_bundled_sample_skipped_when_far_from_entry():
    # Sample BTC ~76k; a 1.00 entry must not be forced onto that series.
    rows, source = resolve_klines_for_trade(
        "BTCUSDT",
        entry=1.0,
        end_price=1.02,
        opened_at=None,
        closed_at=None,
        demo=True,
        public_fetch=lambda symbol, *, days=2.0: (_ for _ in ()).throw(RuntimeError("no net")),
    )
    assert source == "demo_synthetic"
    assert rows[-1]["close"] == pytest.approx(1.02)


def test_handler_chart_and_blocked_live_routes(paper_db, monkeypatch):
    def _fail(symbol: str, *, days: float = 2.0):
        raise RuntimeError("offline on purpose")

    monkeypatch.setattr(
        "crypto_perp_bot.dashboard.chart.fetch_public_klines", _fail
    )
    seed_demo()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        health = json.loads(urlopen(base + "/api/health", timeout=5).read())
        assert health["paper"] is True
        assert health["live_locked"] is True

        snap = json.loads(urlopen(base + "/api/snapshot", timeout=8).read())
        assert snap["paper"] is True
        assert snap["open_trades"]
        assert snap["recent_fills"]
        assert "id" in snap["recent_fills"][0]

        q = urlencode({"kind": "open", "symbol": "BTCUSDT"})
        chart = json.loads(urlopen(base + "/api/chart?" + q, timeout=12).read())
        assert chart["paper"] is True
        assert chart["live_locked"] is True
        assert len(chart["candles"]) >= 8
        assert chart["entry"] > 0
        assert "source" in chart

        fill = snap["recent_fills"][0]
        q2 = urlencode(
            {"kind": "closed", "symbol": fill["symbol"], "id": str(fill["id"])}
        )
        closed = json.loads(urlopen(base + "/api/chart?" + q2, timeout=12).read())
        assert closed["kind"] == "closed"
        assert closed["symbol"] == fill["symbol"]

        page = urlopen(base + "/", timeout=5).read().decode("utf-8")
        assert "Start demo paper" in page
        assert "lightweight-charts" in page

        for path in ("/api/place_order", "/api/transfer", "/api/unlock-live"):
            req = Request(base + path, data=b"{}", method="POST")
            req.add_header("Content-Type", "application/json")
            with pytest.raises(HTTPError) as err:
                urlopen(req, timeout=5)
            assert err.value.code == 404
    finally:
        httpd.shutdown()


def test_fetch_public_klines_is_importable():
    # Used by the dashboard; tests above inject a stand-in so CI stays offline.
    assert callable(fetch_public_klines)
