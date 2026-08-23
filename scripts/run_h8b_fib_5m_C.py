#!/usr/bin/env python3
"""H8b-5m-C lookback sweep — 12/18/24 ×5m. LIVE LOCKED. Does NOT re-run A/B 48."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

os.environ["EXECUTION_MODE"] = "paper"

WINDOW_START = datetime(2026, 2, 16, 0, 0, tzinfo=timezone.utc)
WINDOW_END = datetime(2026, 8, 14, 23, 59, 59, tzinfo=timezone.utc)
DATA_START = datetime(2026, 2, 15, 0, 0, tzinfo=timezone.utc)
EQUITY = 1000.0
SYMBOL = "BTCUSDT"
LOOKBACKS = (12, 18, 24)
MAX_ENTRIES = 6
TIME_STOP_MINUTES = 60  # 45–60m band; 60m (45m is not specified elsewhere)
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
    from crypto_perp_bot.strategy_adapter.h8b_fib_15m import H8B_MAKER_FEE, H8B_TAKER_FEE

    days = (WINDOW_END - WINDOW_START).total_seconds() / 86400.0
    settings = Settings(
        **{
            "EXECUTION_MODE": "paper",
            "PAPER_EQUITY": EQUITY,
            "MAX_RISK_PCT": 0.02,
            "MAKER_FEE": H8B_MAKER_FEE,
            "TAKER_FEE": H8B_TAKER_FEE,
        }
    )
    bot = PerpBot(settings=settings, seed=0, strategy_name="h8b_fib_5m")
    print(
        f"H8b-5m-C · PAPER · LIVE LOCKED · lb={lookback}×5m · "
        f"max{MAX_ENTRIES}/UTC day · time-stop {TIME_STOP_MINUTES}m · "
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
        strategy_name="h8b_fib_5m",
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
    for lb in LOOKBACKS:
        stem = f"h8b_fib_5m_C_lb{lb}"
        report = _run(lb, stem)
        line = _oneline(f"C lb{lb}", report)
        print(line)
        lines.append(line)
        sources = ((report.get("meta") or {}).get("data_sources")) or sources

    summary = {
        "lines": lines,
        "live_orders": False,
        "source": sources,
        "lookbacks": list(LOOKBACKS),
        "time_stop_minutes": TIME_STOP_MINUTES,
        "session_utc": [SESSION_START, SESSION_END],
        "max_entries_per_day": MAX_ENTRIES,
        "note": "Did not re-run A/B 48-bar. LIVE LOCKED.",
    }
    (reports / "h8b_fib_5m_C_summary.md").write_text(
        "# H8b-5m-C lookback sweep (LIVE LOCKED)\n\n"
        + "\n".join(f"- {ln}" for ln in lines)
        + f"\n- source: `{json.dumps(summary['source'])}`\n"
        + f"- lookbacks: {list(LOOKBACKS)} ×5m (not 48)\n"
        + f"- time-stop: {TIME_STOP_MINUTES}m\n"
        + f"- session: {SESSION_START:02d}:00–{SESSION_END:02d}:00 UTC (London open→NY close)\n"
        + f"- max entries/UTC day: {MAX_ENTRIES}\n"
        + "- live orders: **false**\n"
        + "- A/B 48-bar: **not re-run**\n"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
