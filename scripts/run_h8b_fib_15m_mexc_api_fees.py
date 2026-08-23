#!/usr/bin/env python3
"""H8b 15m MEXC API fee-stress paper harness. LIVE LOCKED. No real orders.

Same knobs as the H8b 15m fib618 maker reclaim (BTCUSDT, +2.5R, BE@1R,
90m time-stop, max1/day, stop≥0.4%, risk 2%/3×). Fees are the only change:

  original PASS model : maker 0.02% / taker 0.06%
  THIS run            : maker 0.06% / taker 0.08%  (Pedro: API ≠ Web/App 0%)

1 bp slip on taker/gap entries (fills.py) and on taker/stop exits.
Stop exits force taker. Funding on. Window ≤ 2026-08-14. binance_usdm OK.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

os.environ["EXECUTION_MODE"] = "paper"

WINDOW_START = datetime(2026, 2, 16, 0, 0, tzinfo=timezone.utc)
WINDOW_END = datetime(2026, 8, 14, 23, 59, 59, tzinfo=timezone.utc)
# 48×15m swing warmup (~12h) + pad before first decision day
DATA_START = datetime(2026, 2, 14, 0, 0, tzinfo=timezone.utc)
EQUITY = 1000.0
SYMBOL = "BTCUSDT"

# Original H8b PASS fee model
ORIG_MAKER = 0.0002
ORIG_TAKER = 0.0006
# MEXC API (this run)
MEXC_MAKER = 0.0006
MEXC_TAKER = 0.0008
SLIP_BP = 0.0001  # 1 bp on taker/gap/stop


def _oneline(label: str, report: dict) -> str:
    lg = report.get("lean_gate") or {}
    checks = lg.get("checks") or {}
    failed = [k for k, v in checks.items() if not v]
    verdict = "PASS" if lg.get("passed") else "FAIL"
    fail_s = f" ({', '.join(failed)})" if failed else ""
    cl = report.get("checklist") or {}
    win_ok = "ok" if cl.get("window_le_aug14") else "FAIL"
    return (
        f"{label}: {report.get('equity_start')}→{report.get('equity_end')} "
        f"n={report.get('trade_count')} t/d={report.get('trades_per_day')} "
        f"WR={report.get('win_rate')} PF={report.get('profit_factor')} "
        f"Sharpe={report.get('sharpe')} maxDD%={report.get('max_dd_pct')} "
        f"fees$={report.get('fees_total')} funding$={report.get('funding_paid_net')} "
        f"first={report.get('first_trade')} last={report.get('last_trade')} "
        f"lean={verdict}{fail_s} window≤Aug14={win_ok}"
    )


def _run(*, maker: float, taker: float, stem: str) -> dict:
    from crypto_perp_bot.bot import PerpBot
    from crypto_perp_bot.config.settings import Settings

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
        f"H8b-15m · PAPER · LIVE LOCKED · maker={maker:.4%} taker={taker:.4%} "
        f"+ {SLIP_BP * 10_000:.0f}bp taker/gap/stop · "
        f"window {WINDOW_START.date()}→{WINDOW_END.date()} · prefer=binance_usdm"
    )
    return bot.run_paper_real(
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
        exit_slip_bp=SLIP_BP,
    )


def _lean_vs(orig: dict, mexc: dict) -> str:
    o = bool((orig.get("lean_gate") or {}).get("passed"))
    m = bool((mexc.get("lean_gate") or {}).get("passed"))
    if o and m:
        return "API-fee stress PASS vs original (both lean PASS)."
    if o and not m:
        return "API-fee stress FAIL vs original (original lean PASS → MEXC API FAIL)."
    if (not o) and m:
        return "API-fee stress PASS vs original (original lean FAIL → MEXC API PASS)."
    return "API-fee stress FAIL vs original (both lean FAIL)."


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    os.chdir(root)
    reports = root / "data" / "reports"
    reports.mkdir(parents=True, exist_ok=True)

    orig = _run(maker=ORIG_MAKER, taker=ORIG_TAKER, stem="h8b_fib_15m_original_fees")
    print(_oneline("H8b 15m original maker0.02/taker0.06", orig))
    mexc = _run(maker=MEXC_MAKER, taker=MEXC_TAKER, stem="h8b_fib_15m_mexc_api_fees")
    print(_oneline("H8b 15m MEXC API maker0.06/taker0.08", mexc))

    verdict = _lean_vs(orig, mexc)
    print(verdict)

    # Fold original comparison into the MEXC report artifact.
    mexc["original_h8b_pass_model"] = {
        "maker": ORIG_MAKER,
        "taker": ORIG_TAKER,
        "oneline": _oneline("original", orig),
        "equity_start": orig.get("equity_start"),
        "equity_end": orig.get("equity_end"),
        "trade_count": orig.get("trade_count"),
        "win_rate": orig.get("win_rate"),
        "profit_factor": orig.get("profit_factor"),
        "sharpe": orig.get("sharpe"),
        "max_dd_pct": orig.get("max_dd_pct"),
        "fees_total": orig.get("fees_total"),
        "funding_paid_net": orig.get("funding_paid_net"),
        "first_trade": orig.get("first_trade"),
        "last_trade": orig.get("last_trade"),
        "lean_gate": orig.get("lean_gate"),
    }
    mexc["fee_stress_verdict"] = verdict
    mexc["slip_model"] = (
        "1 bp on taker/gap entries (fills.py) and taker/stop exits "
        "(PaperMatcher.exit_slip_bp). Stop exits force taker fee."
    )
    from crypto_perp_bot.metrics.real_report import write_reports

    write_reports(mexc, reports, stem="h8b_fib_15m_mexc_api_fees")
    md = reports / "h8b_fib_15m_mexc_api_fees.md"
    extra = (
        "\n## Original H8b (maker 0.02% / taker 0.06%) — same knobs / window\n\n"
        f"- `{_oneline('original', orig)}`\n\n"
        "## Verdict\n\n"
        f"{verdict}\n"
        "- LIVE orders: **false**\n"
        "- Strategy knobs unchanged except fees.\n"
        "- Slip: 1 bp on taker/gap/stop; stop exits force taker; funding on.\n"
    )
    md.write_text(md.read_text() + extra)
    (reports / "h8b_fib_15m_mexc_api_fees_summary.md").write_text(
        "# H8b 15m MEXC API fee stress (LIVE LOCKED)\n\n"
        f"- {_oneline('original maker0.02/taker0.06', orig)}\n"
        f"- {_oneline('MEXC API maker0.06/taker0.08', mexc)}\n"
        f"- {verdict}\n"
        f"- source: `{json.dumps((mexc.get('meta') or {}).get('data_sources'))}`\n"
        "- live orders: **false**\n"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
