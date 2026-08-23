from crypto_perp_bot.dashboard.lan import (
    assert_dashboard_token,
    dashboard_live_only,
    dashboard_urls,
    local_lan_ips,
    token_ok,
)


def test_dashboard_urls_localhost(monkeypatch):
    monkeypatch.delenv("DASHBOARD_PUBLIC_URL", raising=False)
    urls = dashboard_urls("127.0.0.1", 8787)
    assert urls[0] == "http://127.0.0.1:8787/"


def test_dashboard_urls_lan_bind_includes_loopback(monkeypatch):
    monkeypatch.delenv("DASHBOARD_PUBLIC_URL", raising=False)
    urls = dashboard_urls("0.0.0.0", 8787)
    assert "http://127.0.0.1:8787/" in urls
    # Extra LAN IPs are optional in CI; helper must not crash.
    assert isinstance(local_lan_ips(), list)


def test_dashboard_urls_public_first(monkeypatch):
    monkeypatch.setenv("DASHBOARD_PUBLIC_URL", "https://h8b.example.com")
    urls = dashboard_urls("127.0.0.1", 8787, token="abc")
    assert urls[0] == "https://h8b.example.com/?token=abc"
    assert "http://127.0.0.1:8787/?token=abc" in urls


def test_token_optional_when_unset(monkeypatch):
    monkeypatch.delenv("DASHBOARD_TOKEN", raising=False)
    monkeypatch.delenv("REQUIRE_DASHBOARD_TOKEN", raising=False)
    assert token_ok("/api/snapshot", {}) is True


def test_token_required_when_set(monkeypatch):
    monkeypatch.setenv("DASHBOARD_TOKEN", "secret")
    monkeypatch.delenv("REQUIRE_DASHBOARD_TOKEN", raising=False)
    assert token_ok("/api/snapshot", {}) is False
    assert token_ok("/api/snapshot?token=secret", {}) is True
    assert token_ok("/api/snapshot", {"X-Dashboard-Token": "secret"}) is True


def test_vps_requires_token_even_when_empty(monkeypatch):
    monkeypatch.delenv("DASHBOARD_TOKEN", raising=False)
    monkeypatch.setenv("REQUIRE_DASHBOARD_TOKEN", "1")
    assert token_ok("/api/snapshot", {}) is False
    assert token_ok("/healthz", {}) is True


def test_healthz_public_when_token_configured(monkeypatch):
    monkeypatch.setenv("DASHBOARD_TOKEN", "secret")
    monkeypatch.setenv("REQUIRE_DASHBOARD_TOKEN", "1")
    assert token_ok("/healthz", {}) is True
    assert token_ok("/healthz?token=wrong", {}) is True
    assert token_ok("/api/health", {}) is False


def test_assert_dashboard_token_exits_on_vps(monkeypatch):
    monkeypatch.delenv("DASHBOARD_TOKEN", raising=False)
    monkeypatch.setenv("REQUIRE_DASHBOARD_TOKEN", "1")
    try:
        assert_dashboard_token()
    except SystemExit as exc:
        assert "DASHBOARD_TOKEN" in str(exc)
    else:
        raise AssertionError("expected SystemExit")


def test_assert_dashboard_token_ok_when_set(monkeypatch):
    monkeypatch.setenv("DASHBOARD_TOKEN", "secret")
    monkeypatch.setenv("REQUIRE_DASHBOARD_TOKEN", "1")
    assert_dashboard_token()


def test_dashboard_live_only_flag(monkeypatch):
    monkeypatch.delenv("DASHBOARD_LIVE_ONLY", raising=False)
    assert dashboard_live_only() is False
    monkeypatch.setenv("DASHBOARD_LIVE_ONLY", "1")
    assert dashboard_live_only() is True
