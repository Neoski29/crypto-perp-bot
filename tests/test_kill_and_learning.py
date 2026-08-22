import tempfile
from pathlib import Path

from crypto_perp_bot.execution.mexc_stub import MexcClientStub
from crypto_perp_bot.kill_switch import KillSwitch
from crypto_perp_bot.learning_loop import TUNABLE, LearningLoop, weakens_risk
from crypto_perp_bot.persistence import Store
from crypto_perp_bot.strategy_adapter.vwap_funding import VwapFundingStrategy


def test_kill_switch_halts_and_revoke_noop():
    client = MexcClientStub(execution_mode="paper")
    ks = KillSwitch(daily_loss_kill_pct=0.03, client=client)
    assert ks.check_daily_loss(9700.0, 10_000.0)  # 3% loss
    assert ks.halted

    result = ks.execute(lambda books: [], {}, "test")
    assert result["halted"]
    assert result["revoke_api_key"]["noop"] is True


def test_live_place_order_blocked():
    client = MexcClientStub()
    try:
        client.place_order(symbol="BTCUSDT", side="BUY")
        assert False, "should have raised"
    except RuntimeError as e:
        assert "DISABLED" in str(e)


def test_learning_rejects_risk_weaken():
    assert weakens_risk("atr_stop_mult", 1.0, 1.5)
    assert not weakens_risk("atr_stop_mult", 1.0, 0.9)
    assert weakens_risk("funding_skip", 0.0005, 0.001)
    assert not weakens_risk("funding_skip", 0.0005, 0.0003)
    assert weakens_risk("trail_m15", 0.75, 1.0)
    assert weakens_risk("max_risk_pct", 0.01, 0.02)
    assert "momentum_bps" not in TUNABLE
    assert "stop_bps" not in TUNABLE

    with tempfile.TemporaryDirectory() as td:
        store = Store(Path(td) / "t.db")
        loop = LearningLoop(store)
        r = loop.propose_one_change("atr_stop_mult", 1.5)
        assert r["accepted"] is False
        r_bad = loop.propose_one_change("stop_bps", 20.0)
        assert r_bad["accepted"] is False
        r2 = loop.propose_one_change("atr_stop_mult", 0.95)
        assert r2["accepted"] is True


def test_learning_applies_one_tunable_to_vwap_strategy():
    with tempfile.TemporaryDirectory() as td:
        store = Store(Path(td) / "t.db")
        loop = LearningLoop(store)
        strat = VwapFundingStrategy()
        assert strat.vwap_buffer_bps == 5.0
        r = loop.propose_one_change("vwap_buffer_bps", 6.0, strategy=strat)
        assert r["accepted"] is True
        assert strat.vwap_buffer_bps == 6.0
        # Only one variable changed
        assert strat.vol_mult == 1.2
        assert loop.state.pending_variable == "vwap_buffer_bps"
        # Persist + reload applies on restart
        loop2 = LearningLoop(store)
        strat2 = VwapFundingStrategy()
        loop2.apply_to_strategy(strat2)
        assert strat2.vwap_buffer_bps == 6.0


def test_learning_never_touches_risk_caps():
    with tempfile.TemporaryDirectory() as td:
        store = Store(Path(td) / "t.db")
        loop = LearningLoop(store)
        r = loop.propose_one_change("max_risk_pct", 0.02)
        assert r["accepted"] is False
        r2 = loop.propose_one_change("hard_cap_leverage", 15.0)
        assert r2["accepted"] is False
