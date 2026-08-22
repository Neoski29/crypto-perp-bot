"""Real feed loader + fee-gap fill path tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from crypto_perp_bot.execution.fills import plan_limit_mid_fill
from crypto_perp_bot.execution.paper import PaperMatcher
from crypto_perp_bot.market_data.historical import (
    FundingStamp,
    SymbolHistory,
    resample_ohlcv,
)
from crypto_perp_bot.market_data.real_feed import RealHistoricalFeed
from crypto_perp_bot.metrics.report import (
    evaluate_paper_gate,
    expectancy_after_fee_stress,
    profit_factor,
)
from crypto_perp_bot.models import Candle, IntentAction, OrderBookSnapshot, Side, TradeIntent
from crypto_perp_bot.risk_engine import RiskEngine


def _c(sym: str, i: int, o: float, h: float, l: float, c: float, base: datetime) -> Candle:
    return Candle(
        symbol=sym,
        ts=base + timedelta(minutes=5 * i),
        open=o,
        high=h,
        low=l,
        close=c,
        volume=100.0,
    )


def test_resample_ohlcv_15m():
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    bars = [
        _c("BTCUSDT", i, 100 + i, 101 + i, 99 + i, 100.5 + i, base) for i in range(9)
    ]
    out = resample_ohlcv(bars, 3)
    assert len(out) == 3
    assert out[0].open == bars[0].open
    assert out[0].close == bars[2].close
    assert out[0].high == max(b.high for b in bars[:3])


def test_maker_mid_fill_when_touched():
    book = OrderBookSnapshot(
        symbol="BTCUSDT",
        bid=99.9,
        ask=100.1,
        bid_depth_10bps_usd=1e5,
        ask_depth_10bps_usd=1e5,
        volume_24h_usd=1e9,
    )
    mid = book.mid
    candle = Candle(
        symbol="BTCUSDT",
        ts=datetime(2026, 1, 1, tzinfo=timezone.utc),
        open=mid,
        high=mid + 1,
        low=mid - 1,
        close=mid + 0.2,
        volume=10,
    )
    plan = plan_limit_mid_fill(Side.LONG, book, candle, want_maker=True, prev_close=mid)
    assert plan.is_maker is True
    assert plan.price == pytest.approx(mid)
    assert plan.reason == "maker_mid"


def test_gap_through_becomes_taker_plus_1bp():
    mid = 100.0
    book = OrderBookSnapshot(
        symbol="BTCUSDT",
        bid=mid * (1 - 0.0001),
        ask=mid * (1 + 0.0001),
        bid_depth_10bps_usd=1e5,
        ask_depth_10bps_usd=1e5,
        volume_24h_usd=1e9,
    )
    candle = Candle(
        symbol="BTCUSDT",
        ts=datetime(2026, 1, 1, tzinfo=timezone.utc),
        open=98.0,
        high=99.5,
        low=97.0,
        close=98.5,
        volume=10,
    )
    plan = plan_limit_mid_fill(
        Side.LONG, book, candle, want_maker=True, prev_close=100.5
    )
    assert plan.is_maker is False
    assert plan.reason == "gap_through_taker"
    assert plan.price == pytest.approx(max(book.ask, candle.open) * 1.0001)


def test_paper_matcher_gap_fill_uses_taker_fee():
    risk = RiskEngine()
    matcher = PaperMatcher(risk)
    mid = 100.0
    book = OrderBookSnapshot(
        symbol="BTCUSDT",
        bid=mid * (1 - 0.0001),
        ask=mid * (1 + 0.0001),
        bid_depth_10bps_usd=1e5,
        ask_depth_10bps_usd=1e5,
        volume_24h_usd=1e9,
    )
    candle = Candle(
        symbol="BTCUSDT",
        ts=datetime(2026, 1, 1, tzinfo=timezone.utc),
        open=98.0,
        high=99.0,
        low=97.0,
        close=98.5,
        volume=10,
    )
    intent = TradeIntent(
        symbol="BTCUSDT",
        side=Side.LONG,
        action=IntentAction.OPEN,
        entry_price=mid,
        stop_price=mid * 0.99,
        size_usd=100.0,
        leverage=3.0,
        is_maker=True,
        expected_edge_bps=80.0,
    )
    ok, reason, pos, fill = matcher.try_open(
        intent,
        equity=10_000.0,
        book=book,
        bar=candle,
        prev_close=100.5,
    )
    assert ok, reason
    assert fill is not None
    assert fill.is_maker is False
    assert fill.fee == pytest.approx(100.0 * 0.0008)


def test_real_historical_feed_replay():
    base = datetime(2026, 6, 1, tzinfo=timezone.utc)
    candles = [
        _c(
            "BTCUSDT",
            i,
            100 + i * 0.01,
            100.5 + i * 0.01,
            99.5 + i * 0.01,
            100.2 + i * 0.01,
            base,
        )
        for i in range(120)
    ]
    funding = [
        FundingStamp(ts=base + timedelta(hours=8 * i), rate=0.0001)
        for i in range(10)
    ]
    ser = SymbolHistory(
        symbol="BTCUSDT",
        candles_5m=candles,
        funding=funding,
        oi_by_ts={},
        source="test",
        oi_known=False,
        meta={"span_days": 120 * 5 / (60 * 24)},
    )
    feed = RealHistoricalFeed({"BTCUSDT": ser}, warmup=60)
    assert feed.available_bars() >= 50
    feed.reset_to_warmup()
    events = feed.advance(1)
    assert isinstance(events, list)
    ctx = feed.bar_context("BTCUSDT")
    assert len(ctx["candles_5m"]) >= 50
    assert ctx["book"].mid > 0
    assert "bar" in ctx
    dq = feed.data_quality()
    assert dq["oi_coverage"]["BTCUSDT"] == 0.0
    assert "test" in feed.source


def test_gates_fail_when_below_thresholds():
    g = evaluate_paper_gate(
        n_closes=10,
        sharpe=0.5,
        max_dd_pct=0.2,
        profit_factor_val=1.0,
        expectancy_2x=-1.0,
    )
    assert g["passed"] is False
    assert g["unlocks_live"] is False
    assert g["checks"]["closes_ge_100"] is False


def test_profit_factor_and_fee_stress():
    pnls = [10.0, -5.0, 8.0, -2.0]
    fees = [1.0, 1.0, 1.0, 1.0]
    pf, reason = profit_factor(pnls)
    assert reason == "ok"
    assert pf == pytest.approx(18 / 7)
    exp2, r2 = expectancy_after_fee_stress(pnls, fees, stress_mult=2.0)
    assert r2 == "ok"
    assert exp2 == pytest.approx(sum(p - 1 for p in pnls) / 4)
