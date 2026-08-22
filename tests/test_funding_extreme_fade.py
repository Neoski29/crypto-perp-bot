"""Focused tests for FundingExtremeFade entry/exit predicates."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from crypto_perp_bot.models import (
    Candle,
    IntentAction,
    OrderBookSnapshot,
    Position,
    PositionLeg,
    Side,
)
from crypto_perp_bot.strategy_adapter.funding_extreme_fade import (
    FundingExtremeFade,
    atr_pct_ok,
    entry_signal,
    fade_side_for_crowd,
    funding_abs_threshold,
    is_funding_extreme,
    manage_exit,
    next_funding_ts,
    prior_funding_rates,
    stop_distance_px,
    stretch_direction,
)
from crypto_perp_bot.strategy_adapter.vwap_funding import be_plus_fees_stop

UTC = timezone.utc
SYM = "BTCUSDT"


@dataclass
class _Stamp:
    ts: datetime
    rate: float


def _ts(i: int, base: datetime | None = None) -> datetime:
    base = base or datetime(2026, 8, 1, 0, 0, tzinfo=UTC)
    return base + timedelta(minutes=5 * i)


def _c(i: int, o: float, h: float, l: float, c: float, v: float = 100.0) -> Candle:
    return Candle(symbol=SYM, ts=_ts(i), open=o, high=h, low=l, close=c, volume=v)


def _book(mid: float = 100.0, funding: float = 0.001, spread_bps: float = 1.0) -> OrderBookSnapshot:
    half = mid * (spread_bps / 10_000.0) / 2.0
    return OrderBookSnapshot(
        symbol=SYM,
        bid=mid - half,
        ask=mid + half,
        bid_depth_10bps_usd=200_000.0,
        ask_depth_10bps_usd=200_000.0,
        volume_24h_usd=5e9,
        funding_rate=funding,
        ts=_ts(100),
    )


def test_funding_abs_threshold_uses_p90_and_floor():
    # Mostly tiny; a few large → p90 above floor
    prior = [0.0001] * 80 + [0.001] * 10
    thr = funding_abs_threshold(prior, floor=0.0003)
    assert thr >= 0.0003
    assert thr == funding_abs_threshold(prior)  # default floor
    # All below floor → floor wins
    assert funding_abs_threshold([0.0001] * 50, floor=0.0003) == 0.0003


def test_is_funding_extreme_requires_prior_and_abs():
    prior = [0.0001] * 40 + [0.0005] * 40
    assert is_funding_extreme(0.001, prior) is True
    assert is_funding_extreme(0.0002, prior) is False  # below max(floor, p90)
    assert is_funding_extreme(0.01, [0.001] * 5) is False  # too few prior


def test_prior_funding_rates_window():
    base = datetime(2026, 8, 20, 0, 0, tzinfo=UTC)
    stamps = [
        _Stamp(base - timedelta(days=40), 0.0001),
        _Stamp(base - timedelta(days=20), 0.0004),
        _Stamp(base - timedelta(days=10), -0.0005),
        _Stamp(base - timedelta(hours=8), 0.001),
        _Stamp(base + timedelta(hours=8), 0.002),  # future
    ]
    last, prior = prior_funding_rates(stamps, asof=base)
    assert last == 0.001
    assert 0.0001 not in prior  # outside 30d before last
    assert 0.0004 in prior and -0.0005 in prior
    assert 0.001 not in prior  # last excluded
    assert 0.002 not in prior


def test_stretch_and_fade_sides():
    # Pos funding + price above VWAP by 1.5 ATR → crowded long → fade short
    assert stretch_direction(103.0, 100.0, 1.0, 0.001) == "long"
    assert fade_side_for_crowd("long") == Side.SHORT
    # Neg funding + below → crowded short → fade long
    assert stretch_direction(97.0, 100.0, 1.0, -0.001) == "short"
    assert fade_side_for_crowd("short") == Side.LONG
    # Wrong direction / insufficient stretch
    assert stretch_direction(103.0, 100.0, 1.0, -0.001) is None
    assert stretch_direction(100.5, 100.0, 1.0, 0.001) is None


def test_atr_pct_and_stop_distance():
    assert atr_pct_ok(0.20, 100.0) is True   # 0.20%
    assert atr_pct_ok(0.10, 100.0) is False  # 0.10% < 0.15%
    # stop = min(1*ATR, 0.8% px)
    assert stop_distance_px(0.50, 100.0) == 0.50
    assert stop_distance_px(2.0, 100.0) == 0.8


def test_entry_signal_fade_short_on_crowded_long():
    prior = [0.0002] * 50 + [0.0006] * 40
    side = entry_signal(
        close=103.0,
        vwap=100.0,
        atr=1.0,
        last_funding=0.001,
        prior_funding=prior,
    )
    assert side == Side.SHORT


def test_entry_signal_skips_dead_tape():
    prior = [0.0002] * 90
    side = entry_signal(
        close=100.2,
        vwap=100.0,
        atr=0.10,  # 0.10% < 0.15%
        last_funding=0.001,
        prior_funding=prior,
    )
    assert side is None


def test_manage_exit_be_then_trail_and_time_stop():
    entry = 100.0
    stop_d = 1.0
    atr = 1.0
    taker = 0.0008
    # Below 1R: no trail tighten beyond initial
    reason, stop, hit = manage_exit(
        side=Side.SHORT,
        entry=entry,
        stop_distance=stop_d,
        atr_at_entry=atr,
        mark=100.5,  # adverse for short, r negative
        current_stop=101.0,
        reached_1r=False,
        bars_open=10,
        clock=datetime(2026, 8, 1, 1, 0, tzinfo=UTC),
        next_funding=datetime(2026, 8, 1, 8, 0, tzinfo=UTC),
        taker_fee=taker,
    )
    assert reason is None
    assert hit is False

    # +1R for short: mark <= entry - stop_d → mark=99
    reason, stop, hit = manage_exit(
        side=Side.SHORT,
        entry=entry,
        stop_distance=stop_d,
        atr_at_entry=atr,
        mark=99.0,
        current_stop=101.0,
        reached_1r=False,
        bars_open=10,
        clock=datetime(2026, 8, 1, 1, 0, tzinfo=UTC),
        next_funding=datetime(2026, 8, 1, 8, 0, tzinfo=UTC),
        taker_fee=taker,
    )
    assert hit is True
    be = be_plus_fees_stop(Side.SHORT, entry, taker)
    # trail = mark + 1.5*ATR = 99 + 1.5 = 100.5; clamp never-widen for short = min
    assert stop <= 101.0
    assert stop <= be or stop <= 100.5

    # Time stop at next funding if never +1R
    reason, stop, hit = manage_exit(
        side=Side.LONG,
        entry=entry,
        stop_distance=stop_d,
        atr_at_entry=atr,
        mark=100.2,
        current_stop=99.0,
        reached_1r=False,
        bars_open=20,
        clock=datetime(2026, 8, 1, 8, 0, tzinfo=UTC),
        next_funding=datetime(2026, 8, 1, 8, 0, tzinfo=UTC),
        taker_fee=taker,
    )
    assert reason == "time_stop_funding"
    assert hit is False


def test_next_funding_ts():
    base = datetime(2026, 8, 1, 0, 0, tzinfo=UTC)
    stamps = [_Stamp(base + timedelta(hours=h), 0.0001) for h in (-8, 8, 16)]
    assert next_funding_ts(stamps, base) == base + timedelta(hours=8)


def test_strategy_opens_fade_and_never_adds():
    # Build elevated ATR / stretch candles ending above VWAP with extreme +funding
    cs = []
    for i in range(60):
        px = 100.0
        cs.append(_c(i, px, px + 0.5, px - 0.5, px, 100.0))
    # Last bars: push close well above VWAP with wide range so ATR healthy
    for i in range(60, 80):
        px = 100.0 + (i - 59) * 0.4
        cs.append(_c(i, px - 0.2, px + 1.0, px - 1.0, px, 100.0))

    base = cs[-1].ts
    # 90 prior funding stamps over ~30d, then extreme last
    stamps = []
    for k in range(90):
        stamps.append(_Stamp(base - timedelta(hours=8 * (90 - k)), 0.0002))
    stamps.append(_Stamp(base - timedelta(hours=1), 0.002))

    strat = FundingExtremeFade(allow_hybrid_add=False)
    book = _book(mid=cs[-1].close, funding=0.002)
    intents = strat.on_bar(
        SYM,
        cs,
        book,
        funding_stamps=stamps,
        clock=base,
    )
    assert len(intents) == 1
    assert intents[0].action == IntentAction.OPEN
    assert intents[0].side == Side.SHORT
    assert intents[0].meta["setup"] == "funding_extreme_fade"
    assert intents[0].stop_price > intents[0].entry_price

    # Open position management: no ADD even if profit_locked
    pos = Position(
        symbol=SYM,
        side=Side.SHORT,
        leverage=3.0,
        legs=[PositionLeg(entry_price=cs[-1].close, size=1.0, stop_price=intents[0].stop_price)],
        profit_locked=True,
    )
    # Seed live state as after open
    strat._live[SYM]["reached_1r"] = True
    out = strat.on_bar(
        SYM,
        cs,
        _book(mid=cs[-1].close - 2.0, funding=0.002),
        position=pos,
        funding_stamps=stamps,
        clock=base + timedelta(minutes=5),
    )
    assert all(i.action != IntentAction.ADD for i in out)
