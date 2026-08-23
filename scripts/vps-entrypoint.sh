#!/usr/bin/env bash
# Always-on H8b on a VPS (Docker). Secrets come from the runtime env / compose
# env_file — never bake keys into the image.
set -euo pipefail
cd /app

export REQUIRE_DASHBOARD_TOKEN="${REQUIRE_DASHBOARD_TOKEN:-1}"
export DASHBOARD_LIVE_ONLY="${DASHBOARD_LIVE_ONLY:-1}"
if [[ -z "${DASHBOARD_TOKEN:-}" ]]; then
  echo "DASHBOARD_TOKEN is required on the VPS. Set it in .env — never commit the value." >&2
  echo "See docs/always-on-vps.md" >&2
  exit 1
fi

export SSL_CERT_FILE="${SSL_CERT_FILE:-$(python -c 'import certifi; print(certifi.where())' 2>/dev/null || true)}"
if [[ -n "${SSL_CERT_FILE}" ]]; then
  export REQUESTS_CA_BUNDLE="${REQUESTS_CA_BUNDLE:-$SSL_CERT_FILE}"
fi

LIVE_ORDERS=()
if [[ "${EXECUTION_MODE:-paper}" == "live" && -n "${MEXC_API_KEY:-}" && -n "${MEXC_API_SECRET:-}" ]]; then
  LIVE_ORDERS=(--live-orders)
  echo "H8b VPS: create_order enabled under HARD CAPS."
else
  echo "H8b VPS: watch/arm only (no keys or EXECUTION_MODE!=live). Withdraw never."
fi

exec python -m crypto_perp_bot.cli.main live start \
  --with-dashboard --host 0.0.0.0 --no-browser \
  "${LIVE_ORDERS[@]}"
