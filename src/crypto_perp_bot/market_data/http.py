"""Shared public-market HTTP helpers. Paper data only — no trading keys."""

from __future__ import annotations

import ssl
from functools import lru_cache

import certifi


@lru_cache(maxsize=1)
def public_ssl_context() -> ssl.SSLContext:
    """TLS context using certifi's CA bundle (Mac python.org / venv friendly)."""
    return ssl.create_default_context(cafile=certifi.where())
