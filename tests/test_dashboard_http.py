"""Dashboard HTTP: public /healthz, token gate on the rest."""

from __future__ import annotations

import json
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

from crypto_perp_bot.dashboard.server import _Handler


def _serve():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    host, port = httpd.server_address[:2]
    return httpd, str(host), int(port)


def test_healthz_is_public(monkeypatch):
    monkeypatch.setenv("DASHBOARD_TOKEN", "vps-secret")
    monkeypatch.setenv("REQUIRE_DASHBOARD_TOKEN", "1")
    httpd, host, port = _serve()
    try:
        conn = HTTPConnection(host, port, timeout=3)
        conn.request("GET", "/healthz")
        resp = conn.getresponse()
        body = json.loads(resp.read().decode())
        conn.close()
        assert resp.status == 200
        assert body == {"ok": True, "service": "h8b"}
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_index_requires_token_on_vps(monkeypatch):
    monkeypatch.setenv("DASHBOARD_TOKEN", "vps-secret")
    monkeypatch.setenv("REQUIRE_DASHBOARD_TOKEN", "1")
    httpd, host, port = _serve()
    try:
        denied = HTTPConnection(host, port, timeout=3)
        denied.request("GET", "/")
        bad = denied.getresponse()
        bad.read()
        denied.close()
        assert bad.status == 401

        ok = HTTPConnection(host, port, timeout=3)
        ok.request("GET", "/?token=vps-secret")
        good = ok.getresponse()
        html = good.read().decode()
        ok.close()
        assert good.status == 200
        assert "H8b" in html
        assert "PAPER" in html
        assert "Start H8b paper" in html
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_live_only_index_has_no_paper_chrome(monkeypatch):
    monkeypatch.setenv("DASHBOARD_TOKEN", "vps-secret")
    monkeypatch.setenv("REQUIRE_DASHBOARD_TOKEN", "1")
    monkeypatch.setenv("DASHBOARD_LIVE_ONLY", "1")
    httpd, host, port = _serve()
    try:
        ok = HTTPConnection(host, port, timeout=3)
        ok.request("GET", "/?token=vps-secret")
        good = ok.getresponse()
        html = good.read().decode()
        ok.close()
        assert good.status == 200
        assert "PAPER" not in html
        assert "Start H8b paper" not in html
        assert "More paper actions" not in html
        assert "Arm H8b" not in html
        assert "ARM/WATCH" not in html
        assert "create_order" not in html
        assert "can_enter" not in html
        assert "ccxt" not in html
        assert "signal_15m_maker" not in html
        assert "margin_need" not in html
        assert "equity_floor" not in html
        assert "LIVE" in html
        assert "Account value" in html
        assert "Profit today" in html
        assert "Open trades" in html
        assert "Account over time" in html
        assert "Recent fills" in html
        assert "Start live" in html
        assert ">Pause<" in html
        assert ">Resume<" in html
        assert ">Flatten<" in html
        assert "Live running" in html
        assert "fillsWrap" in html
        assert "Account value ($)" in html
        assert "Account value ($) by day" in html
        assert "Tap once to hear fills" in html
        assert "AudioContext" in html
        assert "webkitAudioContext" in html
        assert "playEntryChime" in html
        assert "playExitSwoosh" in html
        assert "noticeFills" in html
        assert "document.hidden" in html
        assert "newFillsSince" in html
        assert "classifyFillKind" in html
        assert "if(!pts.length)" in html
        assert "lightweight-charts" in html
        assert 'id="chartModal"' in html
        assert "Tap a fill for entry and exit" in html
        assert "Tap a trade to open its candle chart" in html
        assert "Live trade" in html
        assert "Close chart" in html
        assert "/api/chart" in html
        assert "Paper trade" not in html
        assert "Paper only" not in html
        assert "live trading stays off" not in html
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_live_only_paper_posts_are_404(monkeypatch):
    monkeypatch.setenv("DASHBOARD_TOKEN", "vps-secret")
    monkeypatch.setenv("REQUIRE_DASHBOARD_TOKEN", "1")
    monkeypatch.setenv("DASHBOARD_LIVE_ONLY", "1")
    httpd, host, port = _serve()
    try:
        for path in ("/api/start-h8b", "/api/pause", "/api/resume", "/api/exit"):
            conn = HTTPConnection(host, port, timeout=3)
            conn.request(
                "POST",
                path + "?token=vps-secret",
                body="{}",
                headers={"Content-Type": "application/json", "X-Dashboard-Token": "vps-secret"},
            )
            resp = conn.getresponse()
            body = resp.read().decode()
            conn.close()
            assert resp.status == 404, path
            assert "paper disabled" in body
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_live_only_snapshot_uses_live_equity(monkeypatch):
    monkeypatch.setenv("DASHBOARD_TOKEN", "vps-secret")
    monkeypatch.setenv("REQUIRE_DASHBOARD_TOKEN", "1")
    monkeypatch.setenv("DASHBOARD_LIVE_ONLY", "1")
    from crypto_perp_bot.dashboard import server as dash

    class FakeLive:
        def dashboard_snapshot(self):
            return {
                "ok": True,
                "paper": False,
                "account": {"equity": 1076.3, "available_margin": 1076.3, "day_start_equity": 1000.0},
                "equity": 1076.3,
                "profit_today": 76.3,
                "open_trades": [{"symbol": "BTCUSDT", "side": "long", "upnl": 1.5}],
                "recent_fills": [],
                "equity_curve": [1000.0, 1076.3],
                "can_enter": True,
                "entry_readiness": {"can_enter": True, "reason": "armed_awaiting_signal"},
                "running": True,
                "want_running": True,
                "create_order_enabled": True,
                "has_keys": True,
                "halted": False,
            }

    monkeypatch.setattr(dash, "_LIVE_SESSION", FakeLive())
    httpd, host, port = _serve()
    try:
        conn = HTTPConnection(host, port, timeout=3)
        conn.request("GET", "/api/snapshot?token=vps-secret")
        resp = conn.getresponse()
        body = json.loads(resp.read().decode())
        conn.close()
        assert resp.status == 200
        assert body["paper"] is False
        assert body["live_only"] is True
        assert body["equity"] == 1076.3
        assert body["profit_today"] == 76.3
        assert body["open_trades"][0]["symbol"] == "BTCUSDT"
        assert body["recent_fills"] == []
        assert body["running"] is True
        assert body["equity_curve"]
        assert all(isinstance(p, dict) and "t" in p and "equity" in p for p in body["equity_curve"])
        assert body["equity_curve"][0]["equity"] == 1000.0
        assert body["equity_curve"][-1]["equity"] == 1076.3
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_live_only_snapshot_reconstructs_timestamped_curve(monkeypatch):
    monkeypatch.setenv("DASHBOARD_TOKEN", "vps-secret")
    monkeypatch.setenv("REQUIRE_DASHBOARD_TOKEN", "1")
    monkeypatch.setenv("DASHBOARD_LIVE_ONLY", "1")
    from crypto_perp_bot.dashboard import server as dash

    class FakeLive:
        def dashboard_snapshot(self):
            return {
                "ok": True,
                "paper": False,
                "account": {"equity": 1076.3, "day_start_equity": 1000.0},
                "equity": 1076.3,
                "profit_today": 76.3,
                "open_trades": [],
                "recent_fills": [
                    {
                        "id": "en-1",
                        "symbol": "BTCUSDT",
                        "side": "1",
                        "pnl": 0,
                        "closed_at": "2026-08-27T12:00:00+00:00",
                    },
                    {
                        "id": "ex-2",
                        "symbol": "BTCUSDT",
                        "side": "4",
                        "pnl": 12.5,
                        "reduce_only": True,
                        "closed_at": "2026-08-27T13:00:00+00:00",
                    },
                ],
                "equity_curve": [1000.0],
                "has_keys": True,
                "halted": True,
                "paused": True,
            }

    monkeypatch.setattr(dash, "_LIVE_SESSION", FakeLive())
    httpd, host, port = _serve()
    try:
        conn = HTTPConnection(host, port, timeout=3)
        conn.request("GET", "/api/snapshot?token=vps-secret")
        resp = conn.getresponse()
        body = json.loads(resp.read().decode())
        conn.close()
        assert resp.status == 200
        curve = body["equity_curve"]
        assert all(isinstance(p, dict) and p.get("t") and "equity" in p for p in curve)
        assert curve[0]["equity"] == 1000.0
        assert any(p["equity"] == 1012.5 for p in curve)
        assert curve[-1]["equity"] == 1076.3
        kinds = {f["id"]: f["fill_kind"] for f in body["recent_fills"]}
        assert kinds["en-1"] == "entry"
        assert kinds["ex-2"] == "exit"
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_post_flatten_requires_token(monkeypatch):
    monkeypatch.setenv("DASHBOARD_TOKEN", "vps-secret")
    monkeypatch.setenv("REQUIRE_DASHBOARD_TOKEN", "1")
    httpd, host, port = _serve()
    try:
        conn = HTTPConnection(host, port, timeout=3)
        conn.request("POST", "/api/live/flatten", body="{}", headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        resp.read()
        conn.close()
        assert resp.status == 401
    finally:
        httpd.shutdown()
        httpd.server_close()
