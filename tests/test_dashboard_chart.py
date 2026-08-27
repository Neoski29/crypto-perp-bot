"""Dashboard click-to-chart: live phone path + paper API when the flag is off."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from urllib.parse import urlencode

import pytest

from crypto_perp_bot.dashboard.chart import (
    VISIBLE_MAX_SEC,
    VISIBLE_MIN_SEC,
    _floor_ts,
    build_chart_payload,
    build_live_chart_payload,
    build_synthetic_candles,
    fetch_public_klines,
    normalize_side,
    parse_chart_query,
    resolve_klines_for_trade,
    source_label,
    trade_visible_range,
)
from crypto_perp_bot.dashboard.server import _Handler, _LIVE_ONLY_HTML
from crypto_perp_bot.models import Position, PositionLeg, Side
from crypto_perp_bot.paper_live import reset_session_for_tests
from crypto_perp_bot.persistence.store import Store


def _fail_public(symbol: str, *, days: float = 2.0):
    raise RuntimeError("offline on purpose")


def _aligned_public(entry: float, mark: float):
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
        return rows, "binance_usdtm_futures"

    return _span


@pytest.fixture
def paper_db(monkeypatch, tmp_path):
    monkeypatch.setenv("EXECUTION_MODE", "paper")
    monkeypatch.setenv("DB_PATH", str(tmp_path / "paper.db"))
    monkeypatch.delenv("DASHBOARD_LIVE_ONLY", raising=False)
    reset_session_for_tests()
    yield tmp_path
    reset_session_for_tests()


def _serve():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    host, port = httpd.server_address[:2]
    return httpd, str(host), int(port)


def test_live_only_html_has_approved_chart_ux():
    html = _LIVE_ONLY_HTML
    assert "lightweight-charts" in html
    assert 'id="chartModal"' in html
    assert 'id="chartExit"' in html
    assert "Tap a fill for entry and exit" in html
    assert "Tap a trade to open its candle chart" in html
    assert "Live trade" in html
    assert "Close chart" in html
    assert "/api/chart" in html
    assert "Start live" in html
    assert ">Pause<" in html
    assert ">Resume<" in html
    assert ">Flatten<" in html
    assert "fillsWrap" in html
    assert "Account value ($)" in html
    assert "Account value ($) by day" in html
    assert "Tap once to hear fills" in html
    assert "playEntryChime" in html
    assert "playExitSwoosh" in html
    assert "if(!pts.length)" in html
    assert 'id="fillsTitle"' in html
    assert "class=\"big pause\"" in html or "big pause" in html
    assert "class=\"big panic\"" in html or "big panic" in html
    assert "PAPER" not in html
    assert "Start H8b paper" not in html
    assert "Paper trade" not in html
    assert "Paper only" not in html
    assert "live trading stays off" not in html
    assert "create_order" not in html
    assert "can_enter" not in html
    assert "ccxt" not in html
    assert "CHART_REFRESH_MS=60000" in html
    assert "setVisibleRange" in html
    assert "visible_from" in html
    assert "s==='1'||s==='4'" in html
    assert html.count("if(chartWant) refreshChart") == 1
    assert "setInterval(function(){ if(chartWant) refreshChart(); }, CHART_REFRESH_MS)" in html
    live_tick = html.split("document.getElementById('chartExit')")[-1]
    tick_body = live_tick.split("async function tick()")[1].split("const _tok")[0]
    assert "refreshChart" not in tick_body


def test_normalize_side_maps_mexc_codes():
    assert normalize_side("4") == "long"
    assert normalize_side(4) == "long"
    assert normalize_side("1") == "long"
    assert normalize_side("2") == "short"
    assert normalize_side("3") == "short"
    assert normalize_side("buy") == "long"
    assert normalize_side("SELL") == "short"
    assert normalize_side("long") == "long"
    assert normalize_side("short") == "short"


def test_visible_range_is_about_one_day_around_short_trade():
    opened = datetime(2026, 8, 20, 10, tzinfo=timezone.utc)
    closed = datetime(2026, 8, 20, 12, tzinfo=timezone.utc)
    now = datetime(2026, 8, 23, 15, tzinfo=timezone.utc)
    lo, hi = trade_visible_range(opened, closed, now)
    span = hi - lo
    assert VISIBLE_MIN_SEC <= span <= VISIBLE_MAX_SEC
    assert lo < int(opened.timestamp())
    assert hi > int(closed.timestamp())
    assert hi < int(now.timestamp()) - 86400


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


def test_live_closed_chart_has_entry_and_exit_markers():
    fill = {
        "id": "mexc-9",
        "symbol": "BTCUSDT",
        "side": "long",
        "entry": 100_000.0,
        "exit": 101_200.0,
        "pnl": 8.4,
        "size": 0.01,
        "opened_at": "2026-08-23T10:00:00+00:00",
        "closed_at": "2026-08-23T12:00:00+00:00",
    }
    payload = build_live_chart_payload(
        open_trades=[],
        recent_fills=[fill],
        symbol="BTCUSDT",
        kind="closed",
        trade_id="mexc-9",
        public_fetch=_fail_public,
    )
    assert payload.get("error") is None
    assert payload["paper"] is False
    assert payload["live_only"] is True
    assert payload["kind"] == "closed"
    assert payload["entry"] == pytest.approx(100_000.0)
    assert payload["exit"] == pytest.approx(101_200.0)
    assert payload["exit_line"] == pytest.approx(101_200.0)
    assert payload["exit_time"]
    assert payload["exit_time"] != payload["markers"][0]["time"]
    assert [m["text"] for m in payload["markers"]] == ["Entry", "Exit"]
    assert payload["markers"][1]["color"] != payload["markers"][0]["color"]
    assert payload["pnl"] == pytest.approx(8.4)
    assert len(payload["candles"]) >= 24
    assert payload["source"] == "synthetic_fallback_live"
    assert "live" in payload["source_label"].lower()
    assert "paper" not in payload["source_label"].lower()
    assert payload["interval"] == "5m"
    assert payload["visible_from"] < payload["markers"][0]["time"]
    assert payload["visible_to"] > payload["exit_time"]
    span = payload["visible_to"] - payload["visible_from"]
    assert VISIBLE_MIN_SEC <= span <= VISIBLE_MAX_SEC
    candle_span = payload["candles"][-1]["time"] - payload["candles"][0]["time"]
    assert candle_span >= VISIBLE_MIN_SEC - 2 * 300
    exit_bar = next(r for r in payload["candles"] if r["time"] == payload["exit_time"])
    assert exit_bar["low"] <= payload["exit"] <= exit_bar["high"]


def test_live_chart_maps_mexc_side_four_to_long():
    payload = build_live_chart_payload(
        open_trades=[],
        recent_fills=[
            {
                "id": "mexc-4",
                "symbol": "BTCUSDT",
                "side": "4",
                "entry": 100_000.0,
                "exit": 100_400.0,
                "pnl": 1.2,
                "size": 0.01,
                "opened_at": "2026-08-21T10:00:00+00:00",
                "closed_at": "2026-08-21T11:00:00+00:00",
            }
        ],
        symbol="BTCUSDT",
        kind="closed",
        trade_id="mexc-4",
        public_fetch=_fail_public,
    )
    assert payload.get("error") is None
    assert payload["side"] == "long"
    assert payload["interval"] == "5m"


def test_live_open_chart_entry_only():
    payload = build_live_chart_payload(
        open_trades=[
            {
                "symbol": "BTCUSDT",
                "side": "short",
                "entry": 99_500.0,
                "mark": 99_100.0,
                "upnl": 4.0,
                "size": 0.01,
                "opened_at": "2026-08-23T11:00:00+00:00",
            }
        ],
        recent_fills=[],
        symbol="BTCUSDT",
        kind="open",
        public_fetch=_fail_public,
    )
    assert payload.get("error") is None
    assert payload["kind"] == "open"
    assert payload["entry_line"] == pytest.approx(99_500.0)
    assert payload.get("exit_line") in (None, 0)
    assert payload["markers"][0]["text"] == "Entry"
    assert all(m.get("text") != "Exit" for m in payload["markers"])
    assert payload["current_price"] == pytest.approx(99_100.0)


def test_live_chart_uses_query_entry_exit_when_fill_missing():
    payload = build_live_chart_payload(
        open_trades=[],
        recent_fills=[],
        symbol="BTCUSDT",
        kind="closed",
        entry=70_000.0,
        exit_px=70_400.0,
        opened_at="2026-08-23T09:00:00+00:00",
        closed_at="2026-08-23T11:00:00+00:00",
        public_fetch=_fail_public,
    )
    assert payload.get("error") is None
    assert payload["entry"] == pytest.approx(70_000.0)
    assert payload["exit"] == pytest.approx(70_400.0)
    assert [m["text"] for m in payload["markers"]] == ["Entry", "Exit"]


def test_live_public_klines_used_when_prices_align():
    payload = build_live_chart_payload(
        open_trades=[
            {
                "symbol": "BTCUSDT",
                "side": "long",
                "entry": 80_000.0,
                "mark": 80_200.0,
                "upnl": 1.0,
                "size": 0.01,
                "opened_at": "2026-08-23T11:00:00+00:00",
            }
        ],
        symbol="BTCUSDT",
        kind="open",
        public_fetch=_aligned_public(80_000.0, 80_200.0),
    )
    assert payload["source"] == "binance_usdtm_futures"
    assert "Binance" in payload["source_label"]
    assert len(payload["candles"]) == 40


def test_bundled_sample_skipped_when_far_from_entry():
    rows, source = resolve_klines_for_trade(
        "BTCUSDT",
        entry=1.0,
        end_price=1.02,
        opened_at=None,
        closed_at=None,
        demo=True,
        public_fetch=_fail_public,
    )
    assert source == "demo_synthetic"
    assert rows[-1]["close"] == pytest.approx(1.02)


def test_parse_chart_query_keeps_string_live_ids():
    qs = {
        "kind": ["closed"],
        "symbol": ["btcusdt"],
        "id": ["mexc-abc"],
        "closed_at": ["2026-08-23T12:00:00+00:00"],
        "opened_at": ["2026-08-23T10:00:00+00:00"],
        "entry": ["100000.5"],
        "exit": ["101000"],
    }
    args = parse_chart_query(qs)
    assert args["symbol"] == "BTCUSDT"
    assert args["kind"] == "closed"
    assert args["trade_id"] == "mexc-abc"
    assert args["entry"] == pytest.approx(100000.5)
    assert args["exit"] == pytest.approx(101000.0)


def _paper_bot_with_trades():
    from datetime import datetime, timezone

    from crypto_perp_bot.bot import PerpBot

    bot = PerpBot()
    bot.store.record_closed_trade(
        {
            "symbol": "ETHUSDT",
            "side": "long",
            "entry": 3000.0,
            "exit": 3040.0,
            "size": 0.1,
            "pnl": 4.0,
            "fees": 0.1,
            "leverage": 3.0,
            "closed_at": "2026-08-23T12:00:00+00:00",
            "meta": {"opened_at": "2026-08-23T10:00:00+00:00", "demo": True},
        }
    )
    bot.matcher.positions["BTCUSDT"] = Position(
        symbol="BTCUSDT",
        side=Side.LONG,
        leverage=3.0,
        legs=[PositionLeg(entry_price=66_000.0, size=0.01, stop_price=65_000.0)],
        opened_at=datetime(2026, 8, 23, 11, tzinfo=timezone.utc),
        position_id="p1",
    )
    return bot


def test_paper_seeded_charts_still_work(paper_db):
    bot = _paper_bot_with_trades()
    opens = bot.status()["open_positions"]
    assert opens and opens[0].get("opened_at")
    open_chart = build_chart_payload(
        bot, symbol="BTCUSDT", kind="open", public_fetch=_fail_public
    )
    assert open_chart.get("error") is None
    assert open_chart["paper"] is True
    assert open_chart["markers"][0]["text"] == "Entry"
    fills = bot.store.list_closed_trades(n=10)
    assert fills[0]["id"] >= 1
    closed = build_chart_payload(
        bot,
        symbol=fills[0]["symbol"],
        kind="closed",
        trade_id=int(fills[0]["id"]),
        public_fetch=_fail_public,
    )
    assert [m["text"] for m in closed["markers"]] == ["Entry", "Exit"]
    assert closed["exit_line"] == pytest.approx(float(fills[0]["exit"]))


def test_live_only_chart_http(monkeypatch):
    monkeypatch.setenv("DASHBOARD_TOKEN", "vps-secret")
    monkeypatch.setenv("REQUIRE_DASHBOARD_TOKEN", "1")
    monkeypatch.setenv("DASHBOARD_LIVE_ONLY", "1")
    monkeypatch.setattr(
        "crypto_perp_bot.dashboard.chart.fetch_public_klines", _fail_public
    )
    from crypto_perp_bot.dashboard import server as dash

    class FakeLive:
        def dashboard_snapshot(self):
            return {
                "ok": True,
                "paper": False,
                "account": {
                    "equity": 1076.3,
                    "available_margin": 1076.3,
                    "day_start_equity": 1000.0,
                },
                "equity": 1076.3,
                "profit_today": 76.3,
                "open_trades": [
                    {
                        "symbol": "BTCUSDT",
                        "side": "long",
                        "entry": 100_000.0,
                        "mark": 100_250.0,
                        "upnl": 2.5,
                        "size": 0.01,
                        "opened_at": "2026-08-23T11:00:00+00:00",
                    }
                ],
                "recent_fills": [
                    {
                        "id": "live-7",
                        "symbol": "BTCUSDT",
                        "side": "long",
                        "entry": 99_000.0,
                        "exit": 99_400.0,
                        "pnl": 3.5,
                        "size": 0.01,
                        "opened_at": "2026-08-23T08:00:00+00:00",
                        "closed_at": "2026-08-23T09:30:00+00:00",
                    }
                ],
                "equity_curve": [1000.0, 1076.3],
                "running": True,
                "want_running": True,
                "has_keys": True,
                "halted": False,
            }

    monkeypatch.setattr(dash, "_LIVE_SESSION", FakeLive())
    httpd, host, port = _serve()
    try:
        conn = HTTPConnection(host, port, timeout=8)
        conn.request("GET", "/?token=vps-secret")
        page = conn.getresponse()
        html = page.read().decode()
        conn.close()
        assert page.status == 200
        assert "Live trade" in html
        assert "PAPER" not in html

        snap_c = HTTPConnection(host, port, timeout=8)
        snap_c.request("GET", "/api/snapshot?token=vps-secret")
        snap_r = snap_c.getresponse()
        snap = json.loads(snap_r.read().decode())
        snap_c.close()
        assert snap["live_only"] is True
        assert snap["recent_fills"][0]["entry"] == 99_000.0
        assert snap["recent_fills"][0]["exit"] == 99_400.0
        assert all(isinstance(p, dict) and "t" in p and "equity" in p for p in snap["equity_curve"])
        assert snap["equity_curve"][0]["equity"] == 1000.0
        assert snap["equity_curve"][-1]["equity"] == 1076.3
        assert snap["recent_fills"][0]["fill_kind"] in ("entry", "exit")

        q = urlencode({"kind": "open", "symbol": "BTCUSDT"})
        open_c = HTTPConnection(host, port, timeout=12)
        open_c.request("GET", "/api/chart?" + q + "&token=vps-secret")
        open_r = open_c.getresponse()
        opened = json.loads(open_r.read().decode())
        open_c.close()
        assert open_r.status == 200
        assert opened["paper"] is False
        assert opened["live_only"] is True
        assert opened["kind"] == "open"
        assert opened["entry"] == pytest.approx(100_000.0)
        assert len(opened["candles"]) >= 8
        assert opened["markers"][0]["text"] == "Entry"
        assert all(m.get("text") != "Exit" for m in opened["markers"])

        q2 = urlencode({"kind": "closed", "symbol": "BTCUSDT", "id": "live-7"})
        fill_c = HTTPConnection(host, port, timeout=12)
        fill_c.request("GET", "/api/chart?" + q2 + "&token=vps-secret")
        fill_r = fill_c.getresponse()
        closed = json.loads(fill_r.read().decode())
        fill_c.close()
        assert fill_r.status == 200
        assert closed["kind"] == "closed"
        assert closed["exit_line"] == pytest.approx(99_400.0)
        assert [m["text"] for m in closed["markers"]] == ["Entry", "Exit"]
        assert "paper" not in (closed.get("source_label") or "").lower()
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_paper_chart_http_when_flag_off(paper_db, monkeypatch):
    monkeypatch.delenv("DASHBOARD_LIVE_ONLY", raising=False)
    monkeypatch.setattr(
        "crypto_perp_bot.dashboard.chart.fetch_public_klines", _fail_public
    )
    Store(paper_db / "paper.db").record_closed_trade(
        {
            "symbol": "BTCUSDT",
            "side": "short",
            "entry": 67_000.0,
            "exit": 66_400.0,
            "size": 0.01,
            "pnl": 6.0,
            "fees": 0.2,
            "leverage": 3.0,
            "closed_at": "2026-08-23T14:00:00+00:00",
            "meta": {"opened_at": "2026-08-23T12:00:00+00:00"},
        }
    )
    httpd, host, port = _serve()
    try:
        conn = HTTPConnection(host, port, timeout=12)
        conn.request(
            "GET",
            "/api/chart?" + urlencode({"kind": "closed", "symbol": "BTCUSDT"}),
        )
        resp = conn.getresponse()
        chart = json.loads(resp.read().decode())
        conn.close()
        assert resp.status == 200
        assert chart["paper"] is True
        assert chart["kind"] == "closed"
        assert chart["exit_line"] == pytest.approx(66_400.0)
        assert [m["text"] for m in chart["markers"]] == ["Entry", "Exit"]
        assert len(chart["candles"]) >= 8
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_fetch_public_klines_is_importable():
    assert callable(fetch_public_klines)
    assert "Binance" in source_label("binance_usdtm_futures")
