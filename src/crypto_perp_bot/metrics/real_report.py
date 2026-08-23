"""Real-data paper harness report helpers + pass/fail thresholds."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Sequence

from crypto_perp_bot.metrics.report import expectancy, max_drawdown, win_rate
from crypto_perp_bot.metrics.sharpe import sharpe_stub


# Pass/fail thresholds (does NOT unlock live)
MIN_CLOSES = 100
MIN_SHARPE = 1.0
MAX_DD_PCT = 0.15
MIN_PROFIT_FACTOR = 1.3


def profit_factor(pnls: Sequence[float]) -> tuple[Optional[float], str]:
    gains = sum(float(p) for p in pnls if float(p) > 0)
    losses = sum(-float(p) for p in pnls if float(p) < 0)
    if losses <= 1e-12:
        if gains <= 0:
            return None, "no wins and no losses"
        return None, "no losses (undefined PF)"
    return gains / losses, "ok"


def fee_drag_pct(total_fees: float, gross_abs_pnl: float) -> Optional[float]:
    """Fees as % of gross |pnl| path; None if undefined."""
    if gross_abs_pnl <= 1e-12:
        return None
    return float(total_fees) / float(gross_abs_pnl)


def stress_expectancy_2x_fees(
    pnls: Sequence[float], fees: Sequence[float]
) -> tuple[Optional[float], str]:
    """
    Expectancy after doubling fee drag: pnl_i' = pnl_i - fees_i
    (since pnl already net of 1× fees, subtract another 1× fees).
    """
    if not pnls:
        return None, "no closed trades"
    if len(fees) != len(pnls):
        return None, "fees series length mismatch"
    stressed = [float(p) - float(f) for p, f in zip(pnls, fees)]
    return expectancy(stressed)


def evaluate_gates(report: dict[str, Any]) -> dict[str, Any]:
    closes = int(report.get("trade_count") or 0)
    sharpe = report.get("sharpe")
    dd = report.get("max_dd_pct")
    pf = report.get("profit_factor")
    exp2 = report.get("expectancy_2x_fee_stress")

    checks = {
        "closes_ge_100": closes >= MIN_CLOSES,
        "sharpe_ge_1": sharpe is not None and float(sharpe) >= MIN_SHARPE,
        "max_dd_le_15pct": dd is not None and float(dd) <= MAX_DD_PCT,
        "profit_factor_ge_1_3": pf is not None and float(pf) >= MIN_PROFIT_FACTOR,
        "expectancy_2x_fee_stress_gt_0": exp2 is not None and float(exp2) > 0,
    }
    passed = all(checks.values())
    return {
        "passed": passed,
        "unlocks_live": False,
        "checks": checks,
        "thresholds": {
            "min_closes": MIN_CLOSES,
            "min_sharpe": MIN_SHARPE,
            "max_dd_pct": MAX_DD_PCT,
            "min_profit_factor": MIN_PROFIT_FACTOR,
            "expectancy_2x_fee_stress": ">0",
        },
        "note": "Pass/fail does NOT unlock live trading.",
    }


def build_report(
    *,
    equity_curve: Sequence[float],
    pnls: Sequence[float],
    fees: Sequence[float],
    trades: Sequence[dict[str, Any]],
    data_quality: dict[str, Any],
    meta: dict[str, Any],
) -> dict[str, Any]:
    sharpe_val, sharpe_reason = sharpe_stub(
        pnls, initial_equity=float(equity_curve[0]) if equity_curve else 10_000.0
    )
    dd_abs, dd_pct, dd_reason = max_drawdown(equity_curve)
    exp_val, exp_reason = expectancy(pnls)
    wr_val, wr_reason = win_rate(pnls)
    pf_val, pf_reason = profit_factor(pnls)
    exp2, exp2_reason = stress_expectancy_2x_fees(pnls, fees)
    total_fees = float(sum(float(f) for f in fees))
    gross_abs = float(sum(abs(float(p)) + float(f) for p, f in zip(pnls, fees)))
    # fee drag vs gross |move| approximation
    drag = fee_drag_pct(total_fees, gross_abs) if gross_abs else None

    per_symbol: dict[str, Any] = {}
    for t in trades:
        sym = t.get("symbol") or "?"
        bucket = per_symbol.setdefault(
            sym, {"pnls": [], "fees": [], "count": 0}
        )
        bucket["pnls"].append(float(t.get("pnl") or 0.0))
        bucket["fees"].append(float(t.get("fees") or 0.0))
        bucket["count"] += 1
    per_out = {}
    for sym, b in per_symbol.items():
        e, _ = expectancy(b["pnls"])
        w, _ = win_rate(b["pnls"])
        s, _ = sharpe_stub(b["pnls"], initial_equity=float(equity_curve[0]))
        per_out[sym] = {
            "trade_count": b["count"],
            "expectancy": None if e is None else round(e, 4),
            "win_rate": None if w is None else round(w, 4),
            "sharpe_stub": None if s is None else round(s, 4),
            "pnl_total": round(sum(b["pnls"]), 4),
            "fees_total": round(sum(b["fees"]), 4),
        }

    eq0 = float(equity_curve[0]) if equity_curve else 0.0
    eq1 = float(equity_curve[-1]) if equity_curve else 0.0
    report: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "equity_start": round(eq0, 4),
        "equity_end": round(eq1, 4),
        "pnl_total": round(eq1 - eq0, 4),
        "trade_count": len(pnls),
        "win_rate": None if wr_val is None else round(float(wr_val), 4),
        "expectancy": None if exp_val is None else round(float(exp_val), 4),
        "expectancy_2x_fee_stress": None if exp2 is None else round(float(exp2), 4),
        "sharpe": None if sharpe_val is None else round(float(sharpe_val), 4),
        "sharpe_reason": sharpe_reason,
        "max_dd_dollars": None if dd_abs is None else round(float(dd_abs), 4),
        "max_dd_pct": None if dd_pct is None else round(float(dd_pct), 6),
        "max_dd_reason": dd_reason,
        "profit_factor": None if pf_val is None else round(float(pf_val), 4),
        "profit_factor_reason": pf_reason,
        "fee_drag_pct": None if drag is None else round(float(drag), 4),
        "fees_total": round(total_fees, 4),
        "per_symbol": per_out,
        "combined": {
            "trade_count": len(pnls),
            "pnl_total": round(eq1 - eq0, 4),
            "expectancy": None if exp_val is None else round(float(exp_val), 4),
            "win_rate": None if wr_val is None else round(float(wr_val), 4),
            "sharpe": None if sharpe_val is None else round(float(sharpe_val), 4),
            "max_dd_pct": None if dd_pct is None else round(float(dd_pct), 6),
            "profit_factor": None if pf_val is None else round(float(pf_val), 4),
        },
        "data_quality": data_quality,
        "meta": meta,
        "reasons": {
            "expectancy": exp_reason,
            "win_rate": wr_reason,
            "expectancy_2x": exp2_reason,
        },
    }
    report["gate"] = evaluate_gates(report)
    return report


def write_reports(report: dict[str, Any], out_dir: Path, stem: str = "real_paper_90d") -> dict[str, str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"{stem}.json"
    md_path = out_dir / f"{stem}.md"
    payload = json.dumps(report, indent=2, sort_keys=False)
    md = render_markdown(report)
    json_path.write_text(payload)
    md_path.write_text(md)
    latest_json = out_dir / "real_paper_latest.json"
    latest_md = out_dir / "real_paper_latest.md"
    latest_json.write_text(payload)
    latest_md.write_text(md)
    return {
        "json": str(json_path),
        "markdown": str(md_path),
        "latest_json": str(latest_json),
        "latest_markdown": str(latest_md),
    }


def render_markdown(report: dict[str, Any]) -> str:
    g = report.get("gate") or {}
    dq = report.get("data_quality") or {}
    meta = report.get("meta") or {}
    lines = [
        "# Real-data paper harness report",
        "",
        f"- Generated: `{report.get('generated_at')}`",
        f"- Source(s): `{meta.get('data_sources')}`",
        f"- Symbols: `{meta.get('symbols')}`",
        f"- Days requested: `{meta.get('days_requested')}` / span `{meta.get('span_days')}`",
        f"- Live orders: **false** (paper only)",
        "",
        "## Combined metrics",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Equity | {report.get('equity_start')} → {report.get('equity_end')} |",
        f"| PnL | {report.get('pnl_total')} |",
        f"| Trades | {report.get('trade_count')} |",
        f"| Win rate | {report.get('win_rate')} |",
        f"| Expectancy | {report.get('expectancy')} |",
        f"| Expectancy (2× fee stress) | {report.get('expectancy_2x_fee_stress')} |",
        f"| Sharpe stub | {report.get('sharpe')} |",
        f"| Max DD | {report.get('max_dd_dollars')} ({report.get('max_dd_pct')}) |",
        f"| Profit factor | {report.get('profit_factor')} |",
        f"| Fee drag % | {report.get('fee_drag_pct')} |",
        f"| Fees total | {report.get('fees_total')} |",
        f"| Funding paid net | {report.get('funding_paid_net')} |",
        f"| Trades/day | {report.get('trades_per_day')} |",
        f"| First trade | {report.get('first_trade')} |",
        f"| Last trade | {report.get('last_trade')} |",
        "",
        "## Pass / fail (does **not** unlock live)",
        "",
        f"**Result: {'PASS' if g.get('passed') else 'FAIL'}**",
        "",
    ]
    for k, v in (g.get("checks") or {}).items():
        lines.append(f"- `{k}`: {'ok' if v else 'FAIL'}")
    lg = report.get("lean_gate") or {}
    if lg:
        lines += [
            "",
            "## Lean PASS / FAIL (does **not** unlock live)",
            "",
            f"**Result: {'PASS' if lg.get('passed') else 'FAIL'}**",
            "",
        ]
        for k, v in (lg.get("checks") or {}).items():
            lines.append(f"- `{k}`: {'ok' if v else 'FAIL'}")
        lines.append(f"- top1_win_share: `{lg.get('top1_win_share')}`")
        lines.append(f"- death_miracle: `{lg.get('death_miracle')}`")
    cl = report.get("checklist") or {}
    if cl:
        lines += ["", "## Checklist", ""]
        for k, v in cl.items():
            lines.append(f"- `{k}`: {'ok' if v else 'FAIL'}")
    lines += ["", "## Data quality", "", "```json", json.dumps(dq, indent=2), "```", ""]
    lines += ["## Per symbol", ""]
    for sym, row in (report.get("per_symbol") or {}).items():
        lines.append(f"- **{sym}**: {row}")
    lines.append("")
    return "\n".join(lines)
