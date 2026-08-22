"""Smoke tests for donchian_4h_breakout_ext (keeps base donchian intact)."""

from crypto_perp_bot.strategy_adapter import build_strategy
from crypto_perp_bot.strategy_adapter.donchian_4h_breakout import Donchian4hBreakout
from crypto_perp_bot.strategy_adapter.donchian_4h_breakout_ext import Donchian4hBreakoutExt


def test_ext_is_subclass_distinct_name():
    base = Donchian4hBreakout()
    ext = Donchian4hBreakoutExt()
    assert ext.name == "donchian_4h_breakout_ext"
    assert base.name == "donchian_4h_breakout"
    assert isinstance(ext, Donchian4hBreakout)


def test_build_strategy_ext():
    s = build_strategy("donchian_4h_breakout_ext", leverage=3.0, risk_pct=0.02)
    assert s.name == "donchian_4h_breakout_ext"
    assert s.risk_pct == 0.02
    assert s.allow_hybrid_add is False
