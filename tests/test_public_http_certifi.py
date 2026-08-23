"""Public kline HTTP client uses certifi CA bundle (Mac SSL)."""

from __future__ import annotations

import ssl
from unittest.mock import MagicMock, patch

import certifi

from crypto_perp_bot.market_data.http import public_ssl_context
from crypto_perp_bot.market_data.historical import _http_get_json


def test_public_ssl_context_uses_certifi():
    ctx = public_ssl_context()
    assert isinstance(ctx, ssl.SSLContext)
    # create_default_context(cafile=...) loads certifi's bundle
    assert ctx.check_hostname is True
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert certifi.where()


def test_historical_http_passes_certifi_context():
    fake = MagicMock()
    fake.read.return_value = b'{"ok":true}'
    fake.__enter__.return_value = fake
    fake.__exit__.return_value = False
    with patch("crypto_perp_bot.market_data.historical.urllib.request.urlopen", return_value=fake) as opener:
        out = _http_get_json("https://example.invalid/klines")
    assert out == {"ok": True}
    kwargs = opener.call_args.kwargs
    ctx = kwargs.get("context")
    assert ctx is public_ssl_context()
    assert ctx.verify_mode == ssl.CERT_REQUIRED
