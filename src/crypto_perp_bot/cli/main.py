"""Paper CLI: status / scan / smoke / kill."""

from __future__ import annotations

import json
import os
import sys

import click
from rich.console import Console
from rich.table import Table

# Ensure EXECUTION_MODE defaults to paper
os.environ.setdefault("EXECUTION_MODE", "paper")

console = Console()


def _bot():
    from crypto_perp_bot.bot import PerpBot

    return PerpBot()


@click.group()
@click.version_option(package_name="crypto-perp-bot")
def cli() -> None:
    """Paper-first USDT-M perpetual bot (no live orders)."""


@cli.command("status")
@click.option("--json-out", "as_json", is_flag=True, help="Print raw JSON")
def status_cmd(as_json: bool) -> None:
    """Print bot state."""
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
    console.print(f"  Leverage unlock: {st['unlocked_leverage']}× (hard cap {st['hard_cap_leverage']}× when liq≤stop)")
    console.print(f"  Max risk/trade : {st['max_risk_pct']:.2%}")
    console.print(f"  Fees           : maker {st['fees']['maker']:.4%} / taker {st['fees']['taker']:.4%}")
    console.print(f"  Closed trades  : {st['closed_trades']}")
    console.print(f"  Open positions : {st['open_positions'] or 'none'}")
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
