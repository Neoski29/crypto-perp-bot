"""Paper CLI: status / scan / smoke / paper-run / sim / dashboard / kill."""

from __future__ import annotations

import os
import sys
from typing import Optional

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
    """H8b paper + gated live (ccxt.mexc). Withdraw never."""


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
    }
    prefer = (
        "binance_usdm"
        if strategy in ("h8b_fib_5m", "h8b_fib_15m")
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
    help="Strategy name (vwap_funding_ab | funding_extreme_fade | btc_eth_log_spread_mr | vwap_bounce_vol | donchian_4h_breakout | donchian_4h_breakout_ext | trend_funding_gate_4h | htf_trend_pullback | ema_macd_rsi_4h_confluence | donchian_90_fund_filter | orb_utc_1h | vwap_trend_hold | h8b_fib_15m | h8b_fib_5m)",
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
@click.option("--lan", is_flag=True, help="Bind 0.0.0.0 so a phone on the same Wi‑Fi can open it")
@click.option(
    "--live",
    "live_mode",
    is_flag=True,
    help="Include H8b live watch panel (create_order still gated)",
)
def dashboard_cmd(host: str, port: int, no_browser: bool, lan: bool, live_mode: bool) -> None:
    """Mac dashboard. Default paper. --live adds H8b ccxt watch / gated live."""
    from crypto_perp_bot.dashboard import run_dashboard

    bind = "0.0.0.0" if lan else host
    if live_mode:
        console.print(
            "[bold]H8b dashboard[/bold] — paper + live watch. "
            "create_order gated (equity floor $1000; per-signal margin/stop skip)."
        )
    else:
        os.environ["EXECUTION_MODE"] = "paper"
        console.print("[bold]H8b paper dashboard[/bold] — paper fills. Live panel available via --live.")
    run_dashboard(host=bind, port=port, open_browser=not no_browser, include_live=live_mode)


@cli.command("kill")
@click.option("--reason", default="manual CLI kill")
def kill_cmd(reason: str) -> None:
    """Flatten + halt (paper). Revoke-API-key is no-op stub."""
    bot = _bot()
    result = bot.trigger_kill(reason)
    console.print_json(data=result)


@cli.group("live")
def live_grp() -> None:
    """H8b live (ccxt.mexc swap only) under HARD CAPS. Withdraw never."""


def _live_session(
    *,
    allow_live_orders: bool = False,
    allow_smoke_1_contract: bool = False,
    dry_run: Optional[bool] = None,
):
    from crypto_perp_bot.live.runner import get_live_session

    return get_live_session(
        allow_live_orders=allow_live_orders,
        allow_smoke_1_contract=allow_smoke_1_contract,
        dry_run=dry_run,
    )


@live_grp.command("start")
@click.option(
    "--live-orders",
    is_flag=True,
    help="Allow ccxt create_order when the full-2% gate passes (VPS or Mac + keys)",
)
@click.option(
    "--allow-smoke-1-contract",
    is_flag=True,
    help="Pedro-only: allow 1-contract smoke if 2% size is below exchange min",
)
@click.option("--watch-only", is_flag=True, help="Force dry-run / no create_order")
@click.option("--with-dashboard", is_flag=True, help="Also open the local dashboard")
@click.option(
    "--host",
    default="0.0.0.0",
    show_default=True,
    help="Dashboard bind. 0.0.0.0 = phone on the same Wi‑Fi",
)
@click.option("--port", default=8787, show_default=True, type=int)
@click.option("--no-browser", is_flag=True)
def live_start_cmd(
    live_orders: bool,
    allow_smoke_1_contract: bool,
    watch_only: bool,
    with_dashboard: bool,
    host: str,
    port: int,
    no_browser: bool,
) -> None:
    """Always-on H8b live. Default is watch/arm. create_order needs --live-orders + keys."""
    from crypto_perp_bot.live.caps import LIVE_CAPS

    if live_orders and not watch_only:
        os.environ["EXECUTION_MODE"] = "live"
    dry = True if watch_only or not live_orders else None
    session = _live_session(
        allow_live_orders=bool(live_orders) and not watch_only,
        allow_smoke_1_contract=allow_smoke_1_contract,
        dry_run=dry,
    )
    out = session.start()
    console.print("[bold]H8b LIVE CAPS[/bold]")
    console.print(
        f"  strategy={LIVE_CAPS['strategy']}  signal={LIVE_CAPS['signal']}  "
        f"client={LIVE_CAPS['client']}  lev≤{LIVE_CAPS['max_leverage']}× "
        f"isolated  risk={LIVE_CAPS['risk_pct']:.0%}"
    )
    console.print(
        f"  daily kill −{LIVE_CAPS['daily_kill_pct']:.0%}  max 1/UTC day  "
        f"min stop {LIVE_CAPS['min_stop_pct']:.1%}  "
        f"fees maker {LIVE_CAPS['maker_fee']:.2%} / taker {LIVE_CAPS['taker_fee']:.2%}"
    )
    console.print(
        f"  create_order={session.broker.can_place_live()}  "
        f"dry_run={session.broker.dry_run}  smoke_1c={allow_smoke_1_contract}"
    )
    console.print_json(data=out)
    if with_dashboard:
        from crypto_perp_bot.dashboard import run_dashboard

        console.print("[bold]Dashboard[/bold] — live watch panel on. Ctrl+C stops both.")
        run_dashboard(
            host=host,
            port=port,
            open_browser=not no_browser,
            include_live=True,
            live_session=session,
        )
        return
    console.print("Always-on loop running. Ctrl+C to stop. See docs/always-on-vps.md")
    try:
        while session.loop_running or session.want_running:
            session._stop.wait(2.0)
            if session._stop.is_set():
                break
    except KeyboardInterrupt:
        console.print("\nStopping H8b live…")
    finally:
        session.want_running = False
        session.persist_session()
        session.stop_loop()


@live_grp.command("status")
@click.option("--json-out", "as_json", is_flag=True)
def live_status_cmd(as_json: bool) -> None:
    """Live caps + last gate + account. No orders."""
    session = _live_session(dry_run=True)
    extra = session.snapshot_extra()
    try:
        session._refresh_account()
        extra = session.snapshot_extra()
    except Exception as exc:  # noqa: BLE001
        extra["last_error"] = str(exc)
    if as_json:
        console.print_json(data=extra)
        return
    console.print("[bold]H8b live status[/bold]")
    console.print(f"  client         : {extra.get('client')} {extra.get('ccxt_symbol')}")
    console.print(f"  create_order   : {extra.get('create_order_enabled')} (dry_run={extra.get('dry_run')})")
    acct = extra.get("account") or {}
    eq = acct.get("equity")
    av = acct.get("available_margin")
    console.print(f"  live equity    : {eq if eq is not None else 'n/a (no keys / watch)'}")
    console.print(f"  available mm   : {av if av is not None else 'n/a'}")
    book = extra.get("computed_book") or {}
    ready = extra.get("entry_readiness") or {}
    need = ready.get("margin_need")
    need_s = "n/a (no pending setup)" if need is None else f"{need}"
    skip = ready.get("pending_skip")
    skip_s = f"  pending_skip={skip}" if skip else ""
    console.print(
        f"  computed book  : can_enter={book.get('can_enter', False)}  "
        f"reason={book.get('reason')}  "
        f"equity={book.get('equity')}  "
        f"avail≈{book.get('avail')}  status={book.get('status')}  "
        f"1ctr~${book.get('min_1ctr_notional')} (smoke forbidden)"
    )
    console.print(
        f"  live gate      : can_enter={ready.get('can_enter', False)}  "
        f"reason={ready.get('reason', '-')}{skip_s}  "
        f"margin_need≈{need_s}  avail={ready.get('avail')}  "
        f"floor=${ready.get('equity_floor')}"
    )
    console.print(f"  last action    : {extra.get('last_action') or '-'}")
    stale = extra.get("dropped_stale_gate") or {}
    if stale:
        console.print(
            f"  stale gate     : dropped rev={stale.get('gate_rev')} "
            f"status={stale.get('status')} (expected {stale.get('expected_gate_rev')})"
        )
    gate = (
        extra.get("last_gate")
        or extra.get("last_place_receipt")
        or extra.get("gate_preview")
        or {}
    )
    if gate:
        label = "gate preview" if gate.get("preview") else "last gate"
        console.print(f"  {label:<15}: {gate.get('status')} — {gate.get('reason')}")
        if gate.get("notional_usd") or gate.get("size"):
            risk_eff = gate.get("risk_pct_effective")
            risk_s = f"{float(risk_eff):.4%}" if risk_eff is not None else "n/a"
            console.print(
                f"  last size      : contracts={gate.get('size') or gate.get('contracts')}  "
                f"notional=${gate.get('notional_usd')}  "
                f"risk_pct_effective={risk_s}  "
                f"model={gate.get('size_model')}"
            )
    console.print(f"  halted         : {extra.get('halted')} ({extra.get('halt_reason') or '-'})")
    console.print("  withdraw       : NEVER")


@live_grp.command("pause")
def live_pause_cmd() -> None:
    """Pause new live entries. Does not flatten."""
    session = _live_session()
    console.print_json(data=session.pause())


@live_grp.command("resume")
def live_resume_cmd() -> None:
    """Resume after user pause (caps still enforced)."""
    session = _live_session()
    console.print_json(data=session.resume())


@live_grp.command("flatten")
@click.option("--reason", default="manual CLI flatten")
def live_flatten_cmd(reason: str) -> None:
    """Cancel working orders + reduce-only close. Halt new entries. No withdraw."""
    session = _live_session()
    console.print_json(data=session.flatten(reason))


def main() -> None:
    try:
        cli(standalone_mode=True)
    except SystemExit as e:
        sys.exit(e.code)


if __name__ == "__main__":
    main()
