# Always-on H8b (ccxt.mexc). No secrets in the image — pass .env at runtime.
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DB_PATH=/data/bot.db \
    REQUIRE_DASHBOARD_TOKEN=1

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 10001 --create-home --home-dir /home/h8b h8b \
    && mkdir -p /data \
    && chown h8b:h8b /data

COPY pyproject.toml README.md requirements.txt ./
COPY src ./src
COPY scripts/vps-entrypoint.sh /usr/local/bin/vps-entrypoint.sh

RUN pip install --no-cache-dir . \
    && chmod +x /usr/local/bin/vps-entrypoint.sh \
    && chown -R h8b:h8b /app

USER h8b
EXPOSE 8787
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/healthz', timeout=3)"

ENTRYPOINT ["/usr/local/bin/vps-entrypoint.sh"]
