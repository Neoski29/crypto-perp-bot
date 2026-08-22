from crypto_perp_bot.models import Position, PositionLeg, Side
from crypto_perp_bot.risk_engine import RiskEngine


def test_never_widen_long():
    eng = RiskEngine()
    pos = Position(
        symbol="BTCUSDT",
        side=Side.LONG,
        leverage=3.0,
        legs=[PositionLeg(100.0, 1.0, 99.0)],
        trail_stop=99.0,
    )
    assert not eng.validate_stop_update(pos, 98.5).approved
    assert eng.validate_stop_update(pos, 99.5).approved


def test_never_widen_short():
    eng = RiskEngine()
    pos = Position(
        symbol="BTCUSDT",
        side=Side.SHORT,
        leverage=3.0,
        legs=[PositionLeg(100.0, 1.0, 101.0)],
        trail_stop=101.0,
    )
    assert not eng.validate_stop_update(pos, 101.5).approved
    assert eng.validate_stop_update(pos, 100.5).approved
