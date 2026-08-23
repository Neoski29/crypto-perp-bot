"""LAN / phone / VPS reachability helpers for the H8b dashboard."""

from __future__ import annotations

import os
import socket
from typing import Optional
from urllib.parse import parse_qs, urlparse

# Probe path is public so Docker / Caddy / Fly can health-check without the token.
HEALTHZ_PATHS = frozenset({"/healthz"})


def local_lan_ips() -> list[str]:
    found: list[str] = []
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("8.8.8.8", 80))
        found.append(sock.getsockname()[0])
        sock.close()
    except OSError:
        pass
    try:
        host = socket.gethostname()
        for info in socket.getaddrinfo(host, None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127."):
                found.append(ip)
    except OSError:
        pass
    out: list[str] = []
    for ip in found:
        if ip not in out and not ip.startswith("127."):
            out.append(ip)
    return out


def public_dashboard_base() -> str:
    return (os.environ.get("DASHBOARD_PUBLIC_URL") or "").strip().rstrip("/")


def dashboard_urls(host: str, port: int, token: str = "") -> list[str]:
    q = f"?token={token}" if token else ""
    urls: list[str] = []
    public = public_dashboard_base()
    if public:
        urls.append(f"{public}/{q}")
    urls.append(f"http://127.0.0.1:{int(port)}/{q}")
    bind_all = host in ("0.0.0.0", "::", "")
    if bind_all:
        for ip in local_lan_ips():
            urls.append(f"http://{ip}:{int(port)}/{q}")
    elif host not in ("127.0.0.1", "localhost"):
        urls.append(f"http://{host}:{int(port)}/{q}")
    return list(dict.fromkeys(urls))


def configured_token() -> str:
    return (os.environ.get("DASHBOARD_TOKEN") or "").strip()


def require_dashboard_token() -> bool:
    raw = (os.environ.get("REQUIRE_DASHBOARD_TOKEN") or "").strip().lower()
    return raw in ("1", "true", "yes", "on")


def dashboard_live_only() -> bool:
    """VPS / phone URL: live-only page (no paper chrome). Mac leaves this unset."""
    raw = (os.environ.get("DASHBOARD_LIVE_ONLY") or "").strip().lower()
    return raw in ("1", "true", "yes", "on")


def assert_dashboard_token() -> None:
    """VPS compose sets REQUIRE_DASHBOARD_TOKEN=1. Mac overnight leaves it unset."""
    if require_dashboard_token() and not configured_token():
        raise SystemExit(
            "DASHBOARD_TOKEN is required on the VPS (REQUIRE_DASHBOARD_TOKEN=1). "
            "Set it in .env — never commit the value. See docs/always-on-vps.md."
        )


def request_token(path: str, headers: Optional[dict] = None) -> str:
    qs = parse_qs(urlparse(path).query)
    tok = (qs.get("token") or [""])[0]
    if tok:
        return str(tok)
    hdrs = headers or {}
    return str(hdrs.get("X-Dashboard-Token") or hdrs.get("x-dashboard-token") or "").strip()


def is_public_probe(path: str) -> bool:
    return urlparse(path).path in HEALTHZ_PATHS


def token_ok(path: str, headers: Optional[dict] = None) -> bool:
    if is_public_probe(path):
        return True
    expected = configured_token()
    if require_dashboard_token() and not expected:
        return False
    if not expected:
        return True
    return request_token(path, headers) == expected
