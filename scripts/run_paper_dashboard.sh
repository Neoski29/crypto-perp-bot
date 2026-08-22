#!/usr/bin/env bash
# Mac: from repo root → opens paper dashboard in your browser.
set -euo pipefail
cd "$(dirname "$0")/.."
export EXECUTION_MODE=paper
if [[ -f .venv/bin/activate ]]; then source .venv/bin/activate; fi
exec python -m crypto_perp_bot.cli.main dashboard "$@"
