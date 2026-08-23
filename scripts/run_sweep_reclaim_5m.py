#!/usr/bin/env python3
"""Sweep → maker reclaim 5m paper harness. LIVE LOCKED. Does NOT re-run H8b/fib."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

os.environ["EXECUTION_MODE"] = "paper"

WINDOW_START = datetime(2026, 2, 16, 0, 0, tzinfo=timezone.utc)
WINDOW_END = datetime(2026, 8, 14, 23, 59, 59, tzinfo=timezone.utc)
# 24×5m swing warmup before first decision day
DATA_START = datetime(2026, 2, 15, 0, 0, tzinfo=timezone.utc)
EQUITY = 1000.0
SYMBOL = "BTCUSDT"
# 12 vs 24 is the stated band; primary = 24 (Donchian N-bar). Also one-shot 12.
LOOKBACKS = (24, 12)
MAX_ENTRIES = 6
TIME_STOP_MINUTES = 60  # 45–60m band; 60m
SESSION_START = 7
SESSION_END = 20


def _oneline(label: str, report: dict) -> str:
    lg = report.get("lean_gate") or {}
    verdict = "PASS" if lg.get("passed") else "FAIL"
    cl = report.get("checklist") or {}
    win_ok = "ok" if cl.get("window_le_aug14") else "FAIL"
    return (
        f"{label}: {report.get('equity_start')}→{report.get('equity_end')} "
        f"n={report.get('trade_count')} t/d={report.get('trades_per_day')} "
        f"WR={report.get('win_rate')} PF={report.get('profit_factor')} "
        f"Sharpe={report.get('sharpe')} maxDD%={report.get('max_dd_pct')} "
        f"fees={report.get('fees_total')} funding={report.get('funding_paid_net')} "
        f"first={report.get('first_trade')} last={report.get('last_trade')} "
        f"lean={verdict} window≤Aug14={win_ok}"
    )


def _run(lookback: int, stem: str) -> dict:
    from crypto_perp_bot.bot import PerpBot
    from crypto_perp_bot.config.settings import Settings
    from crypto_perp_bot.strategy_adapter.sweep_reclaim_5m import (
        SWEEP_MAKER_FEE,
        SWEEP_TAKER_FEE,
    )

    days = (WINDOW_END - WINDOW_START).total_seconds() / 86400.0
    settings = Settings(
        **{
            "EXECUTION_MODE": "paper",
            "PAPER_EQUITY": EQUITY,
            "MAX_RISK_PCT": 0.02,
            "MAKER_FEE": SWEEP_MAKER_FEE,
            "TAKER_FEE": SWEEP_TAKER_FEE,
        }
    )
    bot = PerpBot(settings=settings, seed=0, strategy_name="sweep_reclaim_5m")
    print(
        f"Sweep-5m · PAPER · LIVE LOCKED · lb={lookback}×5m Donchian · "
        f"sweep≥0.15% · min stop 0.4% · max{MAX_ENTRIES}/UTC day · "
        f"time-stop {TIME_STOP_MINUTES}m · "
        f"session {SESSION_START:02d}:00–{SESSION_END:02d}:00 UTC · "
        f"window {WINDOW_START.date()}→{WINDOW_END.date()} · prefer=binance_usdm"
    )
    return bot.run_paper_real(
        days=days,
        symbols=[SYMBOL],
        flatten_at_end=True,
        prefer="binance_usdm",
        report_stem=stem,
        equity_start=EQUITY,
        strategy_name="sweep_reclaim_5m",
        start=DATA_START,
        end=WINDOW_END,
        decision_start=WINDOW_START,
        max_entries_per_day=MAX_ENTRIES,
        utc_day_kill=True,
        lean_gate=True,
        hybrid_add=False,
        fixed_leverage=3.0,
        swing_bars=lookback,
        time_stop_minutes=TIME_STOP_MINUTES,
        session_filter=True,
        session_start_hour_utc=SESSION_START,
        session_end_hour_utc=SESSION_END,
    )


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    os.chdir(root)
    reports = root / "data" / "reports"
    reports.mkdir(parents=True, exist_ok=True)

    lines: list[str] = []
    sources = None
    primary = None
    for lb in LOOKBACKS:
        stem = f"sweep_reclaim_5m_lb{lb}"
        report = _run(lb, stem)
        tag = "PRIMARY" if lb == 24 else "one-shot"
        line = _oneline(f"lb{lb} {tag}", report)
        print(line)
        lines.append(line)
        sources = ((report.get("meta") or {}).get("data_sources")) or sources
        if lb == 24:
            primary = report

    summary = {
        "lines": lines,
        "live_orders": False,
        "source": sources,
        "lookbacks": list(LOOKBACKS),
        "primary_lookback": 24,
        "swing_definition": (
            "Donchian N-bar: swing_high=max(high), swing_low=min(low) of the "
            "prior N closed 5m bars BEFORE the signal. Sweep = trade ≥0.15% "
            "beyond that extreme; reclaim = close back through the swept level "
            "on the same closed 5m. LIMIT at swept level; stop = sweep wick. "
            "Min stop 0.4% else skip. Not fib."
        ),
        "time_stop_minutes": TIME_STOP_MINUTES,
        "session_utc": [SESSION_START, SESSION_END],
        "max_entries_per_day": MAX_ENTRIES,
        "note": "Did not re-run H8b/fib A/B/C. Did not stop live H8b 15m. LIVE LOCKED.",
        "primary": _oneline("lb24 PRIMARY", primary) if primary else None,
    }
    (reports / "sweep_reclaim_5m_summary.md").write_text(
        "# Sweep → maker reclaim 5m (LIVE LOCKED)\n\n"
        + "\n".join(f"- {ln}" for ln in lines)
        + f"\n- source: `{json.dumps(summary['source'])}`\n"
        + f"- lookbacks: {list(LOOKBACKS)} ×5m (primary **24**)\n"
        + f"- swing: Donchian N-bar max-high / min-low of prior N closed 5m "
        + "(signal excluded). Sweep ≥0.15% then same-bar close reclaim.\n"
        + f"- time-stop: {TIME_STOP_MINUTES}m (45–60m band; 60m used)\n"
        + f"- session: {SESSION_START:02d}:00–{SESSION_END:02d}:00 UTC (London open→NY close)\n"
        + f"- max entries/UTC day: {MAX_ENTRIES}\n"
        + "- TP +2.5R · BE+fees @ +1R · min stop 0.4% · risk 2% · lev 3× · hybrid OFF\n"
        + "- fees: maker 0.02% / taker 0.06%+1bp · stop force taker · funding on\n"
        + "- live orders: **false**\n"
        + "- H8b/fib A/B/C: **not re-run**\n"
        + "- live H8b 15m dashboard: **not stopped**\n"
    )
    (reports / "sweep_reclaim_5m_summary.json").write_text(
        json.dumps(summary, indent=2)
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
