import tempfile
from pathlib import Path

from crypto_perp_bot.execution.mexc_stub import MexcClientStub
from crypto_perp_bot.kill_switch import KillSwitch
from crypto_perp_bot.learning_loop import LearningLoop, weakens_risk
from crypto_perp_bot.persistence import Store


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
    assert weakens_risk("stop_bps", 25.0, 40.0)
    assert not weakens_risk("stop_bps", 25.0, 20.0)
    assert weakens_risk("max_risk_pct", 0.01, 0.02)

    with tempfile.TemporaryDirectory() as td:
        store = Store(Path(td) / "t.db")
        loop = LearningLoop(store)
        r = loop.propose_one_change("stop_bps", 40.0)
        assert r["accepted"] is False
        r2 = loop.propose_one_change("atr_trail_mult", 1.4)  # slight tighten from 1.5
        assert r2["accepted"] is True
