"""Paper CLI: status / scan / smoke / paper-run / sim / dashboard / kill."""

from __future__ import annotations

import os
import sys

import click
from rich.console import Console
from rich.table import Table

# Ensure EXECUTION_MODE defaults to paper
os.environ.setdefault("EXECUTION_MODE", "paper")

console = Console()


def _bot(**kwargs):
    from crypto_perp_bot.bot import PerpBot

    return PerpBot(**kwargs)


@click.group()
@click.version_option(package_name="crypto-perp-bot")
def cli() -> None:
    """Paper-first USDT-M perpetual bot (no live orders)."""


@cli.command("status")
@click.option("--json-out", "as_json", is_flag=True, help="Print raw JSON")
def status_cmd(as_json: bool) -> None:
    """Print bot state (equity, closed trades, open positions, Sharpe stub)."""
    bot = _bot()
    st = bot.status()
    if as_json:
        console.print_json(data=st)
        return
    console.print("[bold]Perp Bot Status[/bold]")
    console.print(f"  EXECUTION_MODE : {st['execution_mode']}")
    console.print(f"  Equity         : {st['equity']:,.2f} USDT")
    console.print(f"  Day start eq   : {st['day_start_equity']:,.2f}")
    console.print(f"  Halted         : {st['halted']} ({st['halt_reason'] or '-'})")
    console.print(
        f"  Leverage unlock: {st['unlocked_leverage']}× "
        f"(hard cap {st['hard_cap_leverage']}× when liq≤stop)"
    )
    console.print(f"  Max risk/trade : {st['max_risk_pct']:.2%}")
    console.print(
        f"  Fees           : maker {st['fees']['maker']:.4%} / taker {st['fees']['taker']:.4%}"
    )
    console.print(f"  Closed trades  : {st['closed_trades']}")
    opens = st.get("open_positions") or []
    if not opens:
        console.print("  Open positions : none")
    else:
        console.print(f"  Open positions : {st.get('open_position_count', len(opens))}")
        for p in opens:
            console.print(
                f"    - {p['symbol']} {p['side']} entry={p['entry']} "
                f"stop={p['stop']} upnl={p['upnl']}"
            )
    sh = st.get("sharpe_stub") or {}
    if sh.get("n_a") or sh.get("value") is None:
        console.print(f"  Sharpe stub    : n/a ({sh.get('reason', 'unavailable')})")
    else:
        console.print(
            f"  Sharpe stub    : {sh['value']:.4f} "
            f"(from {sh.get('n_trades', '?')} closed PnLs after fees)"
        )
    console.print(
        f"  Paper-gate Sharpe≥{sh.get('paper_gate_threshold', 1.0)} : "
        f"ops checklist only — stub does not auto-pass/fail"
    )
    exp = st.get("expectancy_after_fees") or {}
    if exp.get("n_a") or exp.get("value") is None:
        console.print(f"  Expectancy     : n/a ({exp.get('reason', 'unavailable')})")
    else:
        console.print(
            f"  Expectancy     : {exp['value']:+,.4f} USDT/trade "
            f"(after fees, n={exp.get('n_trades', '?')})"
        )
    wr = st.get("win_rate") or {}
    if wr.get("n_a") or wr.get("value") is None:
        console.print(f"  Win rate       : n/a ({wr.get('reason', 'unavailable')})")
    else:
        console.print(f"  Win rate       : {wr['value']:.2%}")
    dd = st.get("max_drawdown") or {}
    if dd.get("n_a") or dd.get("dollars") is None:
        console.print(f"  Max drawdown   : n/a ({dd.get('reason', 'unavailable')})")
    else:
        console.print(
            f"  Max drawdown   : ${dd['dollars']:,.2f} "
            f"({dd['pct']:.2%} of peak)"
        )
    console.print(f"  Sim bars done  : {st.get('sim_bars_done', 0)}")
    console.print(f"  Universe       : {', '.join(st['universe'])}")
    console.print(f"  Strategy       : {st['strategy']}")
    console.print(f"  Live orders    : {st['paper_gate']['live_orders']} (blocked)")


@cli.command("scan")
@click.option("--json-out", "as_json", is_flag=True)
def scan_cmd(as_json: bool) -> None:
    """Universe scan with spread/depth/volume gates."""
    bot = _bot()
    rows = bot.scan()
    if as_json:
        console.print_json(data=rows)
        return
    table = Table(title="Universe Scan (USDT-M)")
    table.add_column("Symbol")
    table.add_column("Active")
    table.add_column("Mid")
    table.add_column("Spread bps")
    table.add_column("Depth $")
    table.add_column("Gate")
    for r in rows:
        table.add_row(
            r["symbol"],
            "yes" if r["in_active_universe"] else "",
            f"{r['mid']:,.2f}",
            f"{r['spread_bps']:.2f}",
            f"{r['depth_10bps_usd']:,.0f}",
            "OK" if r["gate_ok"] else r["gate_reason"][:40],
        )
    console.print(table)


@cli.command("smoke")
def smoke_cmd() -> None:
    """Run vwap_funding_ab strategy → risk validate (paper intents only)."""
    bot = _bot()
    out = bot.smoke_scan_intents()
    console.print_json(data=out)


def _run_sim(
    days: float | None,
    bars: int | None,
    seed: int,
    flatten: bool,
    *,
    real: bool = False,
    symbols: str | None = None,
) -> None:
    bot = _bot(seed=seed)
    if real:
        syms = [s.strip().upper() for s in (symbols or "BTCUSDT,ETHUSDT").split(",") if s.strip()]
        summary = bot.run_paper_real(
            days=float(days if days is not None else 90.0),
            symbols=syms,
            flatten_at_end=flatten,
        )
        console.print("[bold]Real-data paper harness summary[/bold]")
        console.print_json(data=summary)
        gate = summary.get("gate") or {}
        console.print(
            f"Gate: {'PASS' if gate.get('passed') else 'FAIL'} "
            f"(does not unlock live)  |  trades={summary.get('trade_count')}  "
            f"Sharpe={summary.get('sharpe')}  maxDD={summary.get('max_dd_pct')}  "
            f"PF={summary.get('profit_factor')}"
        )
        paths = summary.get("report_paths") or {}
        if paths:
            console.print(f"Reports: {paths}")
        return
    summary = bot.run_paper(days=days, bars=bars, seed=seed, flatten_at_end=flatten)
    console.print("[bold]Paper run summary[/bold]")
    console.print_json(data=summary)
    console.print(
        f"\nEquity {summary['equity_start']:,.2f} → {summary['equity_end']:,.2f}  "
        f"(Δ {summary['pnl_total']:+,.2f})  |  closed "
        f"{summary.get('closed_trades', summary['closed_trades_delta'])}  |  "
        f"bars {summary['bars_run']}"
    )
    wr = summary.get("win_rate")
    exp = summary.get("expectancy_after_fees")
    dd_abs = summary.get("max_drawdown_dollars")
    dd_pct = summary.get("max_drawdown_pct")
    wr_s = f"{wr:.2%}" if wr is not None else "n/a"
    exp_s = f"{exp:+,.4f}" if exp is not None else "n/a"
    if dd_abs is not None and dd_pct is not None:
        dd_s = f"${dd_abs:,.2f} ({dd_pct:.2%})"
    else:
        dd_s = "n/a"
    console.print(
        f"Win rate {wr_s}  |  Expectancy {exp_s} USDT/trade  |  Max DD {dd_s}"
    )
    sh = summary.get("sharpe_stub") or {}
    if sh.get("n_a") or sh.get("value") is None:
        console.print(f"Sharpe stub (all): n/a ({sh.get('reason')})")
    else:
        console.print(
            f"Sharpe stub (all): {sh['value']:.4f} "
            f"(paper-gate threshold {sh.get('paper_gate_threshold', 1.0)} — not auto-gated)"
        )
    shr = summary.get("sharpe_stub_run") or {}
    if shr.get("n_a") or shr.get("value") is None:
        console.print(f"Sharpe stub (run): n/a ({shr.get('reason')})")
    else:
        console.print(f"Sharpe stub (run): {shr['value']:.4f}")
    if summary.get("feed_note"):
        console.print(f"[dim]{summary['feed_note']}[/dim]")


def _run_real(
    days: float,
    symbols: list[str],
    flatten: bool,
    force_refresh: bool,
    *,
    strategy: str = "vwap_funding_ab",
    equity: float = 1000.0,
) -> None:
    _ = force_refresh  # historical loader uses cache; delete data/raw to refresh
    console.print(
        f"[bold]Real-data paper harness[/bold] days={days} symbols={','.join(symbols)} "
        f"strategy={strategy} equity={equity}"
    )
    okx_strats = {
        "btc_eth_log_spread_mr",
        "funding_extreme_fade",
        "vwap_bounce_vol",
        "donchian_4h_breakout",
        "donchian_4h_breakout_ext",
        "trend_funding_gate_4h",
        "htf_trend_pullback",
        "ema_macd_rsi_4h_confluence",
        "donchian_90_fund_filter",
        "orb_utc_1h",
        "vwap_trend_hold",
        "h8b_fib_15m",
        "h8b_fib_5m",
        "sweep_reclaim_5m",
        "level_stack_5m",
    }
    prefer = (
        "binance_usdm"
        if strategy
        in ("h8b_fib_5m", "h8b_fib_15m", "sweep_reclaim_5m", "level_stack_5m")
        else ("okx" if strategy in okx_strats or strategy.endswith("_mr") else "mexc")
    )
    bot = _bot(seed=0, strategy_name=strategy)
    stem = None
    hybrid_off = {
        "funding_extreme_fade",
        "btc_eth_log_spread_mr",
        "vwap_bounce_vol",
        "donchian_4h_breakout",
        "donchian_4h_breakout_ext",
        "trend_funding_gate_4h",
        "htf_trend_pullback",
        "ema_macd_rsi_4h_confluence",
        "donchian_90_fund_filter",
        "orb_utc_1h",
        "vwap_trend_hold",
        "h8b_fib_15m",
        "h8b_fib_5m",
        "sweep_reclaim_5m",
        "level_stack_5m",
    }
    if strategy in hybrid_off or strategy in okx_strats:
        stem = f"{strategy}_{int(days)}d"
    summary = bot.run_paper_real(
        days=float(days),
        symbols=symbols,
        flatten_at_end=flatten,
        strategy_name=strategy,
        equity_start=float(equity),
        prefer=prefer,
        hybrid_add=False if strategy in hybrid_off else None,
        report_stem=stem,
    )
    console.print_json(data=summary)
    gate = summary.get("gate") or {}
    meta = summary.get("meta") or {}
    console.print(
        f"\nEquity {summary.get('equity_start')} → {summary.get('equity_end')}  "
        f"(Δ {summary.get('pnl_total')})  |  closed {summary.get('trade_count')}  |  "
        f"bars {meta.get('bars_run')}"
    )
    console.print(
        f"Sharpe {summary.get('sharpe')}  |  MaxDD {summary.get('max_dd_pct')}  |  "
        f"PF {summary.get('profit_factor')}  |  fee_drag {summary.get('fee_drag_pct')}  |  "
        f"pass={gate.get('passed')} (live unlock: never)"
    )
    paths = summary.get("report_paths") or {}
    console.print(
        f"Reports: {paths}  |  sources={meta.get('data_sources')}  |  "
        f"span_days={meta.get('span_days')}"
    )


@cli.command("paper-run")
@click.option("--days", default=None, type=float, help="Calendar days (5m bars)")
@click.option(
    "--bars",
    default=None,
    type=int,
    help="Exact number of 5m bars (random-walk; ignored with --real)",
)
@click.option(
    "--seed",
    default=42,
    show_default=True,
    type=int,
    help="Deterministic feed seed (random-walk only)",
)
@click.option(
    "--no-flatten", is_flag=True, help="Leave open positions at end (default: flatten)"
)
@click.option(
    "--real",
    is_flag=True,
    help="Historical USDT-M replay (OKX/MEXC public; not random walk)",
)
@click.option(
    "--symbols",
    default="BTCUSDT,ETHUSDT",
    show_default=True,
    help="Comma-separated symbols (used with --real)",
)
@click.option(
    "--force-refresh", is_flag=True, help="Bypass data/raw cache and refetch"
)
@click.option(
    "--strategy",
    default="vwap_funding_ab",
    show_default=True,
    help="Strategy name (vwap_funding_ab | funding_extreme_fade | btc_eth_log_spread_mr | vwap_bounce_vol | donchian_4h_breakout | donchian_4h_breakout_ext | trend_funding_gate_4h | htf_trend_pullback | ema_macd_rsi_4h_confluence | donchian_90_fund_filter | orb_utc_1h | vwap_trend_hold | h8b_fib_15m | h8b_fib_5m | sweep_reclaim_5m | level_stack_5m)",
)
@click.option(
    "--equity",
    default=1000.0,
    show_default=True,
    type=float,
    help="Starting paper equity for --real harness",
)
def paper_run_cmd(
    days: float | None,
    bars: int | None,
    seed: int,
    no_flatten: bool,
    real: bool,
    symbols: str,
    force_refresh: bool,
    strategy: str,
    equity: float,
) -> None:
    """Multi-day paper smoke. Use --real for historical USDT-M (honest fees)."""
    if real:
        if days is None:
            days = 90.0
        syms = [s.strip().upper() for s in symbols.split(",") if s.strip()]
        _run_real(
            days=float(days),
            symbols=syms,
            flatten=not no_flatten,
            force_refresh=force_refresh,
            strategy=strategy,
            equity=float(equity),
        )
        return
    if bars is None and days is None:
        days = 3.0
    _run_sim(days=days, bars=bars, seed=seed, flatten=not no_flatten)


@cli.command("sim")
@click.option("--bars", "bars", default=None, type=int, help="Number of 5m bars")
@click.option("--days", default=None, type=float, help="Days → bars (288 five-minute bars/day)")
@click.option("--seed", default=42, show_default=True, type=int)
@click.option("--no-flatten", is_flag=True)
def sim_cmd(
    bars: int | None, days: float | None, seed: int, no_flatten: bool
) -> None:
    """Alias for paper-run: advance N bars of paper feed."""
    if bars is None and days is None:
        bars = 288  # 1 day default for sim
    _run_sim(days=days, bars=bars, seed=seed, flatten=not no_flatten)



@cli.command("dashboard")
@click.option("--host", default="127.0.0.1", show_default=True)
@click.option("--port", default=8787, show_default=True, type=int)
@click.option("--no-browser", is_flag=True, help="Do not auto-open browser")
def dashboard_cmd(host: str, port: int, no_browser: bool) -> None:
    """Thin Mac-friendly paper dashboard (local browser). H8b paper; no live orders."""
    os.environ["EXECUTION_MODE"] = "paper"
    from crypto_perp_bot.dashboard import run_dashboard

    console.print("[bold]H8b paper dashboard[/bold] — LIVE LOCKED, simulated fills only.")
    run_dashboard(host=host, port=port, open_browser=not no_browser)


@cli.command("kill")
@click.option("--reason", default="manual CLI kill")
def kill_cmd(reason: str) -> None:
    """Flatten + halt (paper). Revoke-API-key is no-op stub."""
    bot = _bot()
    result = bot.trigger_kill(reason)
    console.print_json(data=result)


def main() -> None:
    try:
        cli(standalone_mode=True)
    except SystemExit as e:
        sys.exit(e.code)


if __name__ == "__main__":
    main()
