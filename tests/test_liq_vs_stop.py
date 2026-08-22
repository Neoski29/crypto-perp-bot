"""liquidation distance must be > stop distance (after fees)."""

from crypto_perp_bot.risk_engine import can_enforce_liq_gt_stop, stop_distance_frac


def test_liq_gt_stop_passes_tight():
    assert can_enforce_liq_gt_stop(3.0, 100.0, 99.0)  # 1% stop, 3x


def test_liq_gt_stop_fails_wide_high_lev():
    # 10% stop at 15x: liq≈6.27% < 10%
    assert not can_enforce_liq_gt_stop(15.0, 100.0, 90.0)


def test_stop_distance_frac():
    assert abs(stop_distance_frac(100.0, 99.0) - 0.01) < 1e-12
