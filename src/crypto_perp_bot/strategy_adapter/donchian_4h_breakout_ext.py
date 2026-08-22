"""
donchian_4h_breakout_ext — same 4h Donchian 20/10 as donchian_4h_breakout.

Extended paper window (365d, min 180 if thin). Universe BTC+ETH+SOL when
historical depth/spread pass gates, else BTC+ETH.
Hard stop min(2×ATR14, 1.5%) sizing/disaster only — no trail.
Equity $1k, risk 2%, 3×, hybrid OFF, max 2 entries/day, daily −3% kill.
Fees 0.06/0.08. OKX. Keeps donchian_4h_breakout module untouched.
"""

from __future__ import annotations

from crypto_perp_bot.strategy_adapter.donchian_4h_breakout import Donchian4hBreakout


class Donchian4hBreakoutExt(Donchian4hBreakout):
    """Identical rules; distinct name for extended-window harness reports."""

    name = "donchian_4h_breakout_ext"
