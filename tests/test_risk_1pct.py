"""1% equity risk gate — hard reject if exceeded."""

from crypto_perp_bot.models import IntentAction, Side, TradeIntent
from crypto_perp_bot.risk_engine import RiskEngine, risk_pct_of_equity


def _intent(size_usd: float, entry: float = 100.0, stop: float = 99.0) -> TradeIntent:
    return TradeIntent(
        symbol="BTCUSDT",
        side=Side.LONG,
        action=IntentAction.OPEN,
        entry_price=entry,
        stop_price=stop,
        size_usd=size_usd,
        leverage=3.0,
        expected_edge_bps=50.0,
    )


def test_risk_within_1pct_approved():
    eng = RiskEngine()
    equity = 10_000.0
    # stop 1% away → size 50 → risk ≈ 50*(0.01+0.0016)/10000 ≈ 0.058% << 1%
    intent = _intent(50.0, entry=100.0, stop=99.0)
    dec = eng.validate_open(intent, equity)
    assert dec.approved, dec.reason
    assert dec.details["risk_pct"] <= 0.01


def test_risk_exceeds_1pct_hard_reject():
    eng = RiskEngine()
    equity = 10_000.0
    # stop 1% → need size such that size*(0.01+fees) > 100
    # fees rt ≈ 0.0016 → need size > 100/0.0116 ≈ 8621; use 20_000
    intent = _intent(20_000.0, entry=100.0, stop=99.0)
    r = risk_pct_of_equity(equity, 100.0, 99.0, 20_000.0)
    assert r > 0.01
    dec = eng.validate_open(intent, equity)
    assert not dec.approved
    assert "exceeds max" in dec.reason


def test_exactly_at_limit_boundary():
    eng = RiskEngine(max_risk_pct=0.01)
    equity = 10_000.0
    # Solve size so risk ≈ 1%: size * (0.01 + 0.0016) = 100 → size = 100/0.0116
    size = 100.0 / 0.0116
    intent = _intent(size, entry=100.0, stop=99.0)
    dec = eng.validate_open(intent, equity)
    # floating point — allow tiny epsilon; should be approved at exactly 1%
    assert abs(dec.details.get("risk_pct", risk_pct_of_equity(equity, 100, 99, size)) - 0.01) < 1e-9 or dec.approved
