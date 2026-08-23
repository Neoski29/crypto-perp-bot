#!/usr/bin/env python3
"""H8b 5m paper harness — Binance USDM historical. LIVE LOCKED. No real orders."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

os.environ["EXECUTION_MODE"] = "paper"

WINDOW_START = datetime(2026, 2, 16, 0, 0, tzinfo=timezone.utc)
WINDOW_END = datetime(2026, 8, 14, 23, 59, 59, tzinfo=timezone.utc)
# 48×5m swing warmup before first decision day
DATA_START = datetime(2026, 2, 15, 0, 0, tzinfo=timezone.utc)
EQUITY = 1000.0
SYMBOL = "BTCUSDT"


def _oneline(label: str, report: dict) -> str:
    lg = report.get("lean_gate") or {}
    verdict = "PASS" if lg.get("passed") else "FAIL"
    return (
        f"{label}: {report.get('equity_start')}→{report.get('equity_end')} "
        f"n={report.get('trade_count')} t/d={report.get('trades_per_day')} "
        f"WR={report.get('win_rate')} PF={report.get('profit_factor')} "
        f"Sharpe={report.get('sharpe')} maxDD%={report.get('max_dd_pct')} "
        f"fees={report.get('fees_total')} funding={report.get('funding_paid_net')} "
        f"first={report.get('first_trade')} last={report.get('last_trade')} "
        f"lean={verdict}"
    )


def _run(max_entries: int, stem: str) -> dict:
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
        f"H8b-5m · PAPER · LIVE LOCKED · max_entries/UTC day={max_entries} · "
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
        max_entries_per_day=max_entries,
        utc_day_kill=True,
        lean_gate=True,
        hybrid_add=False,
        fixed_leverage=3.0,
    )


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    os.chdir(root)
    reports = root / "data" / "reports"
    reports.mkdir(parents=True, exist_ok=True)

    a = _run(1, "h8b_fib_5m_1perday")
    print(_oneline("A max1/day", a))
    b = _run(6, "h8b_fib_5m_6perday")
    print(_oneline("B max6/day", b))

    summary = {
        "A_max1": _oneline("A max1/day", a),
        "B_max6": _oneline("B max6/day", b),
        "live_orders": False,
        "source": ((a.get("meta") or {}).get("data_sources")),
    }
    (reports / "h8b_fib_5m_summary.md").write_text(
        "# H8b 5m paper harness (LIVE LOCKED)\n\n"
        f"- {summary['A_max1']}\n"
        f"- {summary['B_max6']}\n"
        f"- source: `{json.dumps(summary['source'])}`\n"
        "- live orders: **false**\n"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
