#!/usr/bin/env python3
"""Level-stack magnets 5m paper harness (H9). LIVE LOCKED. Does NOT re-run H8b/sweep."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

os.environ["EXECUTION_MODE"] = "paper"

WINDOW_START = datetime(2026, 2, 16, 0, 0, tzinfo=timezone.utc)
WINDOW_END = datetime(2026, 8, 14, 23, 59, 59, tzinfo=timezone.utc)
# Prior ISO week + Asia pad before first decision day
DATA_START = datetime(2026, 2, 2, 0, 0, tzinfo=timezone.utc)
EQUITY = 1000.0
SYMBOL = "BTCUSDT"
MAX_ENTRIES = 6
TIME_STOP_PRIMARY = 90  # 60–90m band; 90m unless 60 is clearly better
TIME_STOP_ALT = 60
SESSION_START = 7
SESSION_END = 20
THIN_TRADES = 20  # lean-gate floor; below this, run all-session one-shot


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


def _lean_passed(report: dict) -> bool:
    return bool((report.get("lean_gate") or {}).get("passed"))


def _net(report: dict) -> float:
    return float(report.get("equity_end") or 0.0) - float(report.get("equity_start") or 0.0)


def _pf(report: dict) -> float:
    v = report.get("profit_factor")
    return float(v) if v is not None else 0.0


def _clearly_better(challenger: dict, baseline: dict) -> bool:
    """60m is clearly better than 90m only if lean flips FAIL→PASS or PF/net both jump."""
    ch_pass = _lean_passed(challenger)
    base_pass = _lean_passed(baseline)
    if ch_pass and not base_pass:
        return True
    if (not ch_pass) and base_pass:
        return False
    ch_n = int(challenger.get("trade_count") or 0)
    base_n = int(baseline.get("trade_count") or 0)
    if ch_n < THIN_TRADES:
        return False
    return (_pf(challenger) >= _pf(baseline) + 0.25) and (_net(challenger) > _net(baseline) + 1e-9)


def _run(
    *,
    stem: str,
    time_stop_minutes: int,
    session_filter: bool,
) -> dict:
    from crypto_perp_bot.bot import PerpBot
    from crypto_perp_bot.config.settings import Settings
    from crypto_perp_bot.strategy_adapter.level_stack_5m import (
        STACK_MAKER_FEE,
        STACK_TAKER_FEE,
    )

    days = (WINDOW_END - WINDOW_START).total_seconds() / 86400.0
    settings = Settings(
        **{
            "EXECUTION_MODE": "paper",
            "PAPER_EQUITY": EQUITY,
            "MAX_RISK_PCT": 0.02,
            "MAKER_FEE": STACK_MAKER_FEE,
            "TAKER_FEE": STACK_TAKER_FEE,
        }
    )
    bot = PerpBot(settings=settings, seed=0, strategy_name="level_stack_5m")
    sess = (
        f"session {SESSION_START:02d}:00–{SESSION_END:02d}:00 UTC"
        if session_filter
        else "ALL sessions"
    )
    print(
        f"H9-5m · PAPER · LIVE LOCKED · prior-day/week + Asia 00–07 UTC · "
        f"first reclaim · stop max(0.5%,1×ATR5m) · max{MAX_ENTRIES}/UTC day · "
        f"time-stop {time_stop_minutes}m · {sess} · "
        f"window {WINDOW_START.date()}→{WINDOW_END.date()} · prefer=binance_usdm"
    )
    return bot.run_paper_real(
        days=days,
        symbols=[SYMBOL],
        flatten_at_end=True,
        prefer="binance_usdm",
        report_stem=stem,
        equity_start=EQUITY,
        strategy_name="level_stack_5m",
        start=DATA_START,
        end=WINDOW_END,
        decision_start=WINDOW_START,
        max_entries_per_day=MAX_ENTRIES,
        utc_day_kill=True,
        lean_gate=True,
        hybrid_add=False,
        fixed_leverage=3.0,
        time_stop_minutes=time_stop_minutes,
        session_filter=session_filter,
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

    ln90 = _run(
        stem="level_stack_5m_ln90",
        time_stop_minutes=TIME_STOP_PRIMARY,
        session_filter=True,
    )
    line90 = _oneline("LN 90m PRIMARY", ln90)
    print(line90)
    lines.append(line90)
    sources = ((ln90.get("meta") or {}).get("data_sources")) or sources

    ln60 = _run(
        stem="level_stack_5m_ln60",
        time_stop_minutes=TIME_STOP_ALT,
        session_filter=True,
    )
    line60 = _oneline("LN 60m one-shot", ln60)
    print(line60)
    lines.append(line60)

    chose_60 = _clearly_better(ln60, ln90)
    headline = ln60 if chose_60 else ln90
    headline_ts = TIME_STOP_ALT if chose_60 else TIME_STOP_PRIMARY
    time_note = (
        f"60m CLEARLY BETTER than 90m — headline uses {headline_ts}m"
        if chose_60
        else f"90m kept (60m not clearly better) — headline uses {headline_ts}m"
    )
    print(time_note)

    all_rep = None
    n_head = int(headline.get("trade_count") or 0)
    if n_head < THIN_TRADES:
        all_rep = _run(
            stem="level_stack_5m_all90",
            time_stop_minutes=headline_ts,
            session_filter=False,
        )
        line_all = _oneline(f"ALL {headline_ts}m one-shot", all_rep)
        print(line_all)
        lines.append(line_all)
        sources = ((all_rep.get("meta") or {}).get("data_sources")) or sources

    summary = {
        "lines": lines,
        "live_orders": False,
        "source": sources,
        "headline_time_stop_minutes": headline_ts,
        "time_stop_note": time_note,
        "session_utc": [SESSION_START, SESSION_END],
        "max_entries_per_day": MAX_ENTRIES,
        "levels": "prior-day H/L + prior-week H/L + Asia 00:00–07:00 UTC",
        "entry": "maker LIMIT on first reclaim touch (pierce then close back through; no VWAP)",
        "stop": "beyond level by max(0.5%, 1×ATR14 5m); never widen",
        "note": "Did not re-run H8b/fib or sweep-reclaim. Did not stop live H8b 15m. LIVE LOCKED.",
        "primary": _oneline(
            f"LN {headline_ts}m HEADLINE", headline
        ),
        "all_session": _oneline(f"ALL {headline_ts}m one-shot", all_rep) if all_rep else None,
    }
    (reports / "level_stack_5m_summary.md").write_text(
        "# Level-stack magnets 5m — H9 (LIVE LOCKED)\n\n"
        + "\n".join(f"- {ln}" for ln in lines)
        + f"\n- headline: {summary['primary']}\n"
        + f"- time-stop: {time_note}\n"
        + f"- source: `{json.dumps(summary['source'])}`\n"
        + "- levels: prior-day H/L + prior-week ISO H/L + Asia 00:00–07:00 UTC "
        + "(today's Asia only after 07:00; else prior Asia)\n"
        + "- entry: first reclaim (pierce then close back through). LIMIT at level. No VWAP. Not fib.\n"
        + f"- time-stop band: 60–90m · headline **{headline_ts}m**\n"
        + f"- session: {SESSION_START:02d}:00–{SESSION_END:02d}:00 UTC (London open→NY close)"
        + (" · all-session one-shot also run (thin book)" if all_rep else "")
        + "\n"
        + f"- max entries/UTC day: {MAX_ENTRIES}\n"
        + "- TP +2.5R · BE+fees @ +1R · stop max(0.5%, 1×ATR5m) · risk 2% · lev 3× · hybrid OFF\n"
        + "- fees: maker 0.02% / taker 0.06%+1bp · stop force taker · funding on\n"
        + "- live orders: **false**\n"
        + "- H8b/fib + sweep-reclaim: **not re-run**\n"
        + "- live H8b 15m dashboard: **not stopped**\n"
    )
    (reports / "level_stack_5m_summary.json").write_text(
        json.dumps(summary, indent=2)
    )
    print(summary["primary"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
