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


def test_signal_15m_maker_wired_emits_open_on_synthetic_reclaim():
    from crypto_perp_bot.models import IntentAction
    from crypto_perp_bot.strategy_adapter.h8b_fib_15m import H8bFib15m
    from run_h8b_local_cache_bt import _book
    from tests.test_h8b_fib_15m import _long_setup_bars

    hist, _entry, _stop = _long_setup_bars()
    strat = H8bFib15m(fill_on_signal=True, maker_fee=0.0006, taker_fee=0.0008)
    assert strat.fill_on_signal is True
    intents = strat.on_bar("BTCUSDT", hist, _book(hist[-1]), clock=hist[-1].ts)
    assert len(intents) == 1
    assert intents[0].action == IntentAction.OPEN
    assert intents[0].is_maker is True
    assert intents[0].meta.get("fill_on_signal") is True


def test_window_zero_trades_is_min_stop_not_fee_or_wiring():
    from run_h8b_local_cache_bt import run_both, run_backtest

    result = run_backtest()
    packet = result["packet"]
    scan = result["setup_scan"]
    assert packet["n_trades"] == 0
    assert packet["start_equity"] == 1076.0
    assert packet["equity_end"] == 1076.0
    assert packet["bar_count"] == 10656
    assert scan["fill_on_signal"] is True
    assert scan["fee_floor_skips"] == 0
    assert scan["raw_reclaim"] > 0
    assert scan["raw_reclaim_stop_too_tight"] == scan["raw_reclaim"]
    assert scan["raw_reclaim_would_signal"] == 0
    assert scan["would_signal"] == 0
    assert scan["max_reclaim_stop_pct"] < 0.004
    assert scan["pass_remake_last_trade"] == "2026-07-07T05:10:00+00:00"
    assert scan["pass_remake_fills_in_window"] == 0


def test_pass_control_also_zero_not_fee_sizing_bug():
    from run_h8b_local_cache_bt import (
        H8B_MAKER_FEE,
        H8B_TAKER_FEE,
        PASS_EQUITY,
        SIZE_PASS_PAPER_2PCT,
        run_both,
    )

    bundle = run_both()
    a = bundle["A_live"]["packet"]
    b = bundle["B_pass"]["packet"]
    assert a["n_trades"] == 0
    assert b["n_trades"] == 0
    assert b["start_equity"] == PASS_EQUITY
    assert b["maker_fee"] == H8B_MAKER_FEE
    assert b["taker_fee"] == H8B_TAKER_FEE
    assert b["size_mode"] == SIZE_PASS_PAPER_2PCT
    assert b["undersized_trades"] == 0
    assert bundle["delta"]["fee_sizing_bug"] is False


def test_pass_remake_has_no_jul15_aug15_fills():
    import json

    remake = json.loads((ROOT / "data" / "reports" / "h8b_fib_15m.json").read_text())
    assert remake["meta"]["fill_rule"] == "signal_15m_maker"
    assert remake["last_trade"] == "2026-07-07T05:10:00+00:00"
    assert remake["first_trade"] == "2026-02-17T02:10:00+00:00"
    assert remake["meta"]["window_end"].startswith("2026-08-14")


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
