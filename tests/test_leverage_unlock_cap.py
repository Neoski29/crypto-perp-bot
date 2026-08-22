"""Staged leverage unlock + 5× hard cap when liq ≤ stop."""

from crypto_perp_bot.models import IntentAction, Side, TradeIntent
from crypto_perp_bot.risk_engine import (
    RiskEngine,
    can_enforce_liq_gt_stop,
    capped_leverage,
    liquidation_distance_frac,
)


def test_staged_unlock_rungs():
    eng = RiskEngine()
    assert eng.unlocked_leverage == 3.0
    assert eng.try_unlock_next_rung(False) == 3.0
    assert eng.try_unlock_next_rung(True) == 5.0
    assert eng.try_unlock_next_rung(True) == 8.0
    assert eng.try_unlock_next_rung(True) == 15.0
    assert eng.try_unlock_next_rung(True) == 15.0  # already max


def test_hard_cap_5x_when_liq_not_gt_stop():
    # Wide stop: 5% stop → at 15× liq dist ≈ 1/15 - 0.004 ≈ 0.0627 > 0.05?
    # Use wider stop 8%: liq at 5x ≈ 0.2-0.004=0.196 > 0.08 ok
    # At 15×: 1/15-0.004≈0.0627; stop 8% → cannot enforce → cap at 5
    entry, stop = 100.0, 92.0  # 8% stop
    assert not can_enforce_liq_gt_stop(15.0, entry, stop, is_maker=False)
    lev = capped_leverage(15.0, entry, stop, hard_cap=5.0)
    assert lev <= 5.0


def test_tight_stop_allows_higher_when_unlocked_and_liq_ok():
    entry, stop = 100.0, 99.5  # 0.5% stop
    # 3× liq ≈ 0.333-0.004 > 0.005 ok
    assert can_enforce_liq_gt_stop(3.0, entry, stop)
    lev = capped_leverage(3.0, entry, stop, hard_cap=5.0)
    assert lev == 3.0


def test_validate_open_respects_unlock_and_cap():
    eng = RiskEngine()
    eng.set_unlocked_leverage(3.0)
    intent = TradeIntent(
        symbol="ETHUSDT",
        side=Side.LONG,
        action=IntentAction.OPEN,
        entry_price=100.0,
        stop_price=92.0,  # 8% — unsafe at high lev
        size_usd=50.0,
        leverage=15.0,
        expected_edge_bps=200.0,
    )
    dec = eng.validate_open(intent, equity=10_000.0)
    # Either rejected for liq or approved with capped lev ≤5
    if dec.approved:
        assert dec.adjusted_leverage is not None
        assert dec.adjusted_leverage <= 5.0
    else:
        assert "liquidation" in dec.reason or "risk" in dec.reason


def test_liq_distance_formula():
    d = liquidation_distance_frac(5.0, Side.LONG)
    assert abs(d - (0.2 - 0.004)) < 1e-9
