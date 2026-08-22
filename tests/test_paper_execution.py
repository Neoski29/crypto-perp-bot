from crypto_perp_bot.execution.paper import PaperMatcher
from crypto_perp_bot.market_data.feed import PaperFeed
from crypto_perp_bot.models import IntentAction, Side, TradeIntent
from crypto_perp_bot.risk_engine import RiskEngine


def test_paper_open_and_flatten():
    risk = RiskEngine()
    matcher = PaperMatcher(risk)
    feed = PaperFeed()
    book = feed.snapshot("BTCUSDT", spread_bps=1.0)
    intent = TradeIntent(
        symbol="BTCUSDT",
        side=Side.LONG,
        action=IntentAction.OPEN,
        entry_price=book.mid,
        stop_price=book.mid * 0.997,
        size_usd=100.0,
        leverage=3.0,
        expected_edge_bps=50.0,
    )
    ok, reason, pos, fill = matcher.try_open(intent, equity=10_000.0, book=book)
    assert ok, reason
    assert pos is not None and fill is not None
    fills = matcher.flatten_all({"BTCUSDT": book})
    assert len(fills) == 1
    assert "BTCUSDT" not in matcher.positions
