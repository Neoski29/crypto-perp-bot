#!/usr/bin/env python3
"""H8b 15m paper.

Default: live-paper dashboard (later-bar re-touch). LIVE LOCKED.

  python scripts/run_h8b_fib_15m.py --harness

Locked PASS remake on binance_usdm, fill_on_signal maker @ fib618,
window 2026-02-16→2026-08-14. Fees default maker 0.02% / taker 0.06%.
Does not place live orders.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

os.environ["EXECUTION_MODE"] = "paper"

WINDOW_START = datetime(2026, 2, 16, 0, 0, tzinfo=timezone.utc)
WINDOW_END = datetime(2026, 8, 14, 23, 59, 59, tzinfo=timezone.utc)
DATA_START = datetime(2026, 2, 14, 0, 0, tzinfo=timezone.utc)
EQUITY = 1000.0
SYMBOL = "BTCUSDT"
LOCKED_MAKER = 0.0002
LOCKED_TAKER = 0.0006


def _oneline(label: str, report: dict) -> str:
    lg = report.get("lean_gate") or {}
    checks = lg.get("checks") or {}
    failed = [k for k, v in checks.items() if not v]
    verdict = "PASS" if lg.get("passed") else "FAIL"
    fail_s = f" ({', '.join(failed)})" if failed else ""
    meta = report.get("meta") or {}
    src = (report.get("data_source") or meta.get("data_sources") or {})
    fees = (meta.get("fees") or {})
    return (
        f"{label}: {report.get('equity_start')}→{report.get('equity_end')} "
        f"n={report.get('trade_count')} WR={report.get('win_rate')} "
        f"PF={report.get('profit_factor')} Sharpe={report.get('sharpe')} "
        f"maxDD%={report.get('max_dd_pct')} fees$={report.get('fees_total')} "
        f"funding$={report.get('funding_paid_net')} "
        f"first={report.get('first_trade')} last={report.get('last_trade')} "
        f"bars={report.get('bars_run')} fill={meta.get('fill_rule')} "
        f"data_source={src} fees={fees.get('maker')}/{fees.get('taker')} "
        f"lean={verdict}{fail_s}"
    )


def run_harness(*, maker: float, taker: float, stem: str, exit_slip_bp: float = 0.0) -> dict:
    from crypto_perp_bot.bot import PerpBot
    from crypto_perp_bot.config.settings import Settings
    from crypto_perp_bot.metrics.real_report import write_reports

    days = (WINDOW_END - WINDOW_START).total_seconds() / 86400.0
    settings = Settings(
        **{
            "EXECUTION_MODE": "paper",
            "PAPER_EQUITY": EQUITY,
            "MAX_RISK_PCT": 0.02,
            "MAKER_FEE": maker,
            "TAKER_FEE": taker,
        }
    )
    bot = PerpBot(settings=settings, seed=0, strategy_name="h8b_fib_15m")
    print(
        f"H8b-15m PASS remake · PAPER · LIVE LOCKED · "
        f"fill_on_signal · maker={maker:.4%} taker={taker:.4%} · "
        f"data_source=binance_usdm · {WINDOW_START.date()}→{WINDOW_END.date()}"
    )
    report = bot.run_paper_real(
        days=days,
        symbols=[SYMBOL],
        flatten_at_end=True,
        prefer="binance_usdm",
        report_stem=stem,
        equity_start=EQUITY,
        strategy_name="h8b_fib_15m",
        start=DATA_START,
        end=WINDOW_END,
        decision_start=WINDOW_START,
        max_entries_per_day=1,
        utc_day_kill=True,
        lean_gate=True,
        hybrid_add=False,
        fixed_leverage=3.0,
        maker_fee=maker,
        taker_fee=taker,
        exit_slip_bp=float(exit_slip_bp),
        fill_on_signal=True,
    )
    report["fee_schedule"] = {"maker": maker, "taker": taker, "label": stem}
    report["data_source"] = (report.get("data_source") or {"BTCUSDT": "binance_usdm"})
    root = Path(__file__).resolve().parents[1]
    write_reports(report, root / "data" / "reports", stem=stem)
    return report


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument(
        "--harness",
        action="store_true",
        help="Run locked PASS remake (binance_usdm historical). Default: dashboard.",
    )
    p.add_argument("--fee-endpoints", action="store_true", help="Also run 0/0.01 and 0/0.08")
    args = p.parse_args()
    if not args.harness:
        from crypto_perp_bot.dashboard import run_dashboard

        print("H8b · PAPER · LIVE LOCKED")
        print("Public 5m BTCUSDT → H8b signals → paper fills only.")
        run_dashboard(open_browser=True)
        return 0

    root = Path(__file__).resolve().parents[1]
    os.chdir(root)
    reports = root / "data" / "reports"
    reports.mkdir(parents=True, exist_ok=True)

    locked = run_harness(maker=LOCKED_MAKER, taker=LOCKED_TAKER, stem="h8b_fib_15m")
    print(_oneline("LOCKED remake maker0.02/taker0.06", locked))

    extra_lines = []
    if args.fee_endpoints:
        a = run_harness(maker=0.0, taker=0.0001, stem="h8b_fib_15m_fee_0_001")
        print(_oneline("fee-endpoint maker0/taker0.01", a))
        extra_lines.append(_oneline("maker0/taker0.01", a))
        b = run_harness(maker=0.0, taker=0.0008, stem="h8b_fib_15m_fee_0_008")
        print(_oneline("fee-endpoint maker0/taker0.08", b))
        extra_lines.append(_oneline("maker0/taker0.08", b))

    md = reports / "h8b_fib_15m.md"
    body = (
        "# H8b 15m locked PASS remake (LIVE LOCKED)\n\n"
        f"- data_source: `binance_usdm`\n"
        f"- fee schedule: maker 0.02% / taker 0.06%\n"
        f"- fill_rule: `{((locked.get('meta') or {}).get('fill_rule'))}`\n"
        f"- {_oneline('remake', locked)}\n"
        f"- locked target: 50tr $1269 PF1.68 fee$160\n"
    )
    if extra_lines:
        body += "\n## Fee endpoints (report only, does not unlock live)\n\n"
        for line in extra_lines:
            body += f"- {line}\n"
    md.write_text(body)
    (reports / "h8b_fib_15m_summary.md").write_text(
        body + f"\n```json\n{json.dumps(locked.get('lean_gate'), indent=2)}\n```\n"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
