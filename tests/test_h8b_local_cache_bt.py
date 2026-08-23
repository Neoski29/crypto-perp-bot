"""Local-cache H8b harness — no HTTP, cache shape + live undersize sizing."""

from __future__ import annotations

import sys
from pathlib import Path

from crypto_perp_bot.live.caps import evaluate_live_entry

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from run_h8b_local_cache_bt import CACHE_PATH, START_EQUITY, load_local_cache  # noqa: E402


def test_local_cache_loads_without_network():
    candles, meta = load_local_cache(CACHE_PATH)
    assert meta["source"] == "binance_usdm_local_cache"
    assert meta["bar_count"] == 10656
    assert len(candles) == 10656
    assert candles[0].ts.isoformat().startswith("2026-07-10T00:00:00")
    assert candles[-1].ts.isoformat().startswith("2026-08-15T23:55:00")
    assert CACHE_PATH.is_relative_to(ROOT) or str(CACHE_PATH).startswith(str(ROOT))


def test_start_equity_is_1076_not_1000():
    assert START_EQUITY == 1076.0


def test_tight_stop_undersizes_at_1076_avail():
    entry, stop = 100_000.0, 99_600.0  # 0.40%
    gate = evaluate_live_entry(
        equity=1076.0,
        available_margin=1076.0,
        entry=entry,
        stop=stop,
    )
    assert gate.approved
    assert gate.size_model == "sized_to_avail_margin"
    assert gate.risk_pct_effective < 0.02
    assert gate.leverage <= 3.0
