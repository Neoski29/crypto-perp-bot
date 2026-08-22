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
    _floor_ts,
    build_chart_payload,
    build_synthetic_candles,
    fetch_public_klines,
    resolve_klines_for_trade,
    source_label,
)
from crypto_perp_bot.dashboard.server import (
    DASHBOARD_VERSION,
    _Handler,
    _INDEX_HTML,
    seed_demo,
)


@pytest.fixture
def paper_db(monkeypatch, tmp_path):
    monkeypatch.setenv("EXECUTION_MODE", "paper")
    monkeypatch.setenv("DB_PATH", str(tmp_path / "paper.db"))
    return tmp_path


def test_html_keeps_paper_controls_and_chart():
    html = _INDEX_HTML
    assert "Start demo paper" in html
    assert "Pause trading" in html
    assert "Panic / Exit all open trades" in html
    assert "Resume trading" in html
    assert "Transfer profits to wallet" in html
    assert "disabled" in html
    assert "Coming when live is unlocked" in html
    assert "More paper actions" not in html
    assert "lightweight-charts" in html
    assert "Tap a trade to open its candle chart" in html
    assert "entry and exit" in html
    assert "Account value ($)" in html
    assert "fillsWrap" in html
    assert "Closed fills" in html
    assert "Alerts on" in html
    assert "Alerts muted" in html
    assert 'id="chartExit"' in html
    assert "Closes this paper trade only" in html
    assert "Already closed" in html
    assert 'id="chartExitHint"' in html
    assert "/api/chart" in html
    assert "/api/exit" in html
    assert "place_order" not in html
    assert "LIVE LOCKED" in html
    assert DASHBOARD_VERSION == "paper-dashboard v5"
    assert DASHBOARD_VERSION in html
    assert "{{DASHBOARD_VERSION}}" not in html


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
    assert any(r["low"] <= 66_000.0 <= r["high"] for r in rows)
    exit_ts = 1_700_000_000 + 300 * 30
    with_exit = build_synthetic_candles(
        symbol="BTCUSDT",
        entry=66_000.0,
        end_price=66_200.0,
        start_ts=1_700_000_000,
        end_ts=1_700_000_000 + 300 * 40,
        entry_ts=1_700_000_000 + 300 * 10,
        exit_ts=exit_ts,
        seed="demo",
    )
    bar = next(r for r in with_exit if r["time"] == _floor_ts(exit_ts))
    assert bar["low"] <= 66_200.0 <= bar["high"]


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
    assert open_chart.get("exit_line") in (None, 0)
    assert all(m.get("text") != "Exit" for m in open_chart["markers"])

    fills = bot.store.list_closed_trades(n=10)
    assert fills[0]["closed_at"]
    assert (fills[0].get("meta") or {}).get("exited_at")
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
    assert closed["exit_line"] == pytest.approx(float(fills[0]["exit"]))
    assert closed["exit_time"]
    assert closed["exit_time"] != closed["markers"][0]["time"]
    labels = [m["text"] for m in closed["markers"]]
    assert labels == ["Entry", "Exit"]
    assert closed["markers"][1]["color"] != closed["markers"][0]["color"]
    assert closed["pnl"] == pytest.approx(float(fills[0]["pnl"]))
    assert len(closed["candles"]) >= 24
    assert closed["source"] == "demo_synthetic"
    exit_bar = next(r for r in closed["candles"] if r["time"] == closed["exit_time"])
    assert exit_bar["low"] <= closed["exit"] <= exit_bar["high"]


def test_public_klines_used_when_prices_align(paper_db):
    seed_demo()
    from crypto_perp_bot.bot import PerpBot

    bot = PerpBot()
    opens = bot.status()["open_positions"]
    entry = float(opens[0]["entry"])
    mark = float(opens[0]["mark"] or entry)
    lo, hi = min(entry, mark) * 0.99, max(entry, mark) * 1.01

    def _span(symbol: str, *, days: float = 2.0):
        rows = []
        t0 = 1_700_000_000
        for i in range(40):
            frac = i / 39
            px = lo + (hi - lo) * frac
            rows.append(
                {
                    "time": t0 + i * 300,
                    "open": px,
                    "high": px * 1.001,
                    "low": px * 0.999,
                    "close": px,
                    "volume": 10.0,
                }
            )
        return rows, "mexc_contract"

    payload = build_chart_payload(
        bot,
        symbol="BTCUSDT",
        kind="open",
        public_fetch=_span,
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
        assert health["dashboard_version"] == DASHBOARD_VERSION

        snap = json.loads(urlopen(base + "/api/snapshot", timeout=8).read())
        assert snap["paper"] is True
        assert snap["dashboard_version"] == DASHBOARD_VERSION
        assert snap["open_trades"]
        assert snap["recent_fills"]
        assert snap["fills_total"] >= len(snap["recent_fills"])
        assert snap["fills_limit"] >= 500
        assert "id" in snap["recent_fills"][0]
        curve = snap["equity_curve"]
        assert isinstance(curve, list) and len(curve) >= 2
        assert "t" in curve[0] and "equity" in curve[0]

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
        assert closed["exit_line"] == pytest.approx(float(fill["exit"]))
        assert [m["text"] for m in closed["markers"]] == ["Entry", "Exit"]

        page = urlopen(base + "/", timeout=5).read().decode("utf-8")
        assert "Start demo paper" in page
        assert "lightweight-charts" in page
        assert 'id="chartExit"' in page

        req_exit = Request(
            base + "/api/exit",
            data=json.dumps({"symbol": "BTCUSDT"}).encode(),
            method="POST",
        )
        req_exit.add_header("Content-Type", "application/json")
        exited = json.loads(urlopen(req_exit, timeout=8).read())
        assert exited.get("ok") is True
        assert any(c.get("symbol") == "BTCUSDT" for c in (exited.get("closed") or []))

        snap2 = json.loads(urlopen(base + "/api/snapshot", timeout=8).read())
        assert not any(
            (o.get("symbol") or "").upper() == "BTCUSDT"
            for o in (snap2.get("open_trades") or [])
        )
        after = json.loads(
            urlopen(
                base + "/api/chart?" + urlencode({"kind": "closed", "symbol": "BTCUSDT"}),
                timeout=12,
            ).read()
        )
        assert after["kind"] == "closed"
        assert [m["text"] for m in after["markers"]] == ["Entry", "Exit"]
        assert after["exit_line"]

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
