from crypto_perp_bot.dashboard.lan import dashboard_urls, local_lan_ips, token_ok


def test_dashboard_urls_localhost():
    urls = dashboard_urls("127.0.0.1", 8787)
    assert urls[0] == "http://127.0.0.1:8787/"


def test_dashboard_urls_lan_bind_includes_loopback():
    urls = dashboard_urls("0.0.0.0", 8787)
    assert "http://127.0.0.1:8787/" in urls
    # Extra LAN IPs are optional in CI; helper must not crash.
    assert isinstance(local_lan_ips(), list)


def test_token_optional_when_unset(monkeypatch):
    monkeypatch.delenv("DASHBOARD_TOKEN", raising=False)
    assert token_ok("/api/snapshot", {}) is True


def test_token_required_when_set(monkeypatch):
    monkeypatch.setenv("DASHBOARD_TOKEN", "secret")
    assert token_ok("/api/snapshot", {}) is False
    assert token_ok("/api/snapshot?token=secret", {}) is True
    assert token_ok("/api/snapshot", {"X-Dashboard-Token": "secret"}) is True
