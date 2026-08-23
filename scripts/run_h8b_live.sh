#!/usr/bin/env bash
# Mac always-on H8b live (ccxt.mexc). Cloud: do not run with keys.
# Usage: caffeinate -dims ./scripts/run_h8b_live.sh
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ -f .venv/bin/activate ]]; then source .venv/bin/activate; fi
if [[ -f .env ]]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi
export SSL_CERT_FILE="${SSL_CERT_FILE:-$(python3 -c 'import certifi; print(certifi.where())' 2>/dev/null || true)}"
if [[ -n "${SSL_CERT_FILE}" ]]; then
  export REQUESTS_CA_BUNDLE="${REQUESTS_CA_BUNDLE:-$SSL_CERT_FILE}"
fi

LIVE_ORDERS=()
if [[ "${EXECUTION_MODE:-paper}" == "live" && -n "${MEXC_API_KEY:-}" && -n "${MEXC_API_SECRET:-}" ]]; then
  LIVE_ORDERS=(--live-orders)
  echo "H8b live: create_order enabled under HARD CAPS (defer_until_topup still on)."
else
  echo "H8b live: watch/arm only (no keys or EXECUTION_MODE!=live). Withdraw never."
fi

exec python -m crypto_perp_bot.cli.main live start --with-dashboard --host 0.0.0.0 "${LIVE_ORDERS[@]}"
