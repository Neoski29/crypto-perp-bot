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
