#!/usr/bin/env python3
"""H8b paper helper — does NOT run a historical 90d harness.

Starts the existing paper dashboard (H8b live paper: public 5m + simulated fills).
LIVE exchange keys stay locked. No real order placement.
"""

from __future__ import annotations

import os
import sys


def main() -> int:
    os.environ["EXECUTION_MODE"] = "paper"
    from crypto_perp_bot.dashboard import run_dashboard

    print("H8b · PAPER · LIVE LOCKED")
    print("Public 5m BTCUSDT → H8b signals → paper fills only.")
    run_dashboard(open_browser=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
