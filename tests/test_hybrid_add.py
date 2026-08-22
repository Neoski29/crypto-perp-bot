"""Hybrid add rules: bank profit, one add ≤50%, combined risk ≤1%, tighter trail."""

from crypto_perp_bot.models import (
    IntentAction,
    OrderBookSnapshot,
    Position,
    PositionLeg,
    Side,
    TradeIntent,
)
from crypto_perp_bot.risk_engine import RiskEngine


def _pos(entry=100.0, size=1.0, stop=99.5) -> Position:
    return Position(
        symbol="BTCUSDT",
        side=Side.LONG,
        leverage=3.0,
        legs=[PositionLeg(entry_price=entry, size=size, stop_price=stop)],
        trail_stop=stop,
        profit_locked=False,
        add_count=0,
    )


def _add_intent(size_usd: float, entry=100.0, stop=99.5) -> TradeIntent:
    return TradeIntent(
        symbol="BTCUSDT",
        side=Side.LONG,
        action=IntentAction.ADD,
        entry_price=entry,
        stop_price=stop,
        size_usd=size_usd,
        leverage=3.0,
    )


def test_add_requires_profit_banked():
    eng = RiskEngine()
    pos = _pos()
    dec = eng.validate_add(
        _add_intent(40.0),
        pos,
        equity_at_add_decision=10_000.0,
        profit_banked=False,
        tighter_trail_set=True,
    )
    assert not dec.approved
    assert "bank/lock profit" in dec.reason


def test_add_at_most_one():
    eng = RiskEngine()
    pos = _pos()
    pos.add_count = 1
    pos.profit_locked = True
    dec = eng.validate_add(
        _add_intent(40.0),
        pos,
        equity_at_add_decision=10_000.0,
        profit_banked=True,
        tighter_trail_set=True,
    )
    assert not dec.approved
    assert "ONE add" in dec.reason


def test_add_size_max_50pct():
    eng = RiskEngine()
    pos = _pos(entry=100.0, size=1.0)  # notional 100
    pos.profit_locked = True
    dec = eng.validate_add(
        _add_intent(60.0),  # >50
        pos,
        equity_at_add_decision=10_000.0,
        profit_banked=True,
        tighter_trail_set=True,
    )
    assert not dec.approved
    assert "50%" in dec.reason or "original" in dec.reason


def test_add_combined_risk_gate():
    eng = RiskEngine()
    # Large original risk already near 1%
    pos = _pos(entry=100.0, size=80.0, stop=99.0)  # notional 8000, stop 1%+fees
    pos.profit_locked = True
    dec = eng.validate_add(
        _add_intent(4000.0, entry=100.0, stop=99.0),
        pos,
        equity_at_add_decision=10_000.0,
        profit_banked=True,
        tighter_trail_set=True,
    )
    assert not dec.approved
    assert "combined remaining risk" in dec.reason


def test_add_requires_tighter_trail():
    eng = RiskEngine()
    pos = _pos(entry=100.0, size=1.0, stop=99.5)
    pos.profit_locked = True
    dec = eng.validate_add(
        _add_intent(40.0),
        pos,
        equity_at_add_decision=10_000.0,
        profit_banked=True,
        tighter_trail_set=False,
    )
    assert not dec.approved
    assert "tighter trail" in dec.reason


def test_add_rejects_adverse_funding_and_blown_spread():
    eng = RiskEngine()
    pos = _pos()
    pos.profit_locked = True
    dec = eng.validate_add(
        _add_intent(40.0),
        pos,
        equity_at_add_decision=10_000.0,
        funding_adverse=True,
        profit_banked=True,
        tighter_trail_set=True,
    )
    assert not dec.approved
    assert "funding" in dec.reason

    book = OrderBookSnapshot(
        symbol="BTCUSDT",
        bid=100.0,
        ask=100.1,  # ~10 bps
        bid_depth_10bps_usd=100_000,
        ask_depth_10bps_usd=100_000,
        volume_24h_usd=1e9,
    )
    assert book.spread_bps > 3.0
    dec2 = eng.validate_add(
        _add_intent(40.0),
        pos,
        equity_at_add_decision=10_000.0,
        book=book,
        profit_banked=True,
        tighter_trail_set=True,
    )
    assert not dec2.approved
    assert "spread" in dec2.reason


def test_add_happy_path():
    eng = RiskEngine()
    pos = _pos(entry=100.0, size=1.0, stop=99.7)
    pos.profit_locked = True
    dec = eng.validate_add(
        _add_intent(40.0, entry=100.0, stop=99.7),
        pos,
        equity_at_add_decision=10_000.0,
        profit_banked=True,
        tighter_trail_set=True,
    )
    assert dec.approved, dec.reason
