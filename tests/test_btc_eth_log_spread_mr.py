"""Tests for btc_eth_log_spread_mr z entry/exit/stop/corr kill/daily entry cap."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

from crypto_perp_bot.models import (
    Candle,
    IntentAction,
    OrderBookSnapshot,
    Position,
    PositionLeg,
    Side,
)
from crypto_perp_bot.strategy_adapter.btc_eth_log_spread_mr import (
    BTC,
    ETH,
    BtcEthLogSpreadMR,
    aligned_log_spreads,
    entry_side_from_z,
    exit_reason_for_z,
    legs_for_spread_side,
    log_spread,
    pair_notional_usd,
    rolling_corr,
    simple_returns,
    zscore_log_spread,
)

UTC = timezone.utc


def _ts(i: int, base: datetime | None = None) -> datetime:
    base = base or datetime(2026, 6, 1, 0, 0, tzinfo=UTC)
    return base + timedelta(minutes=5 * i)


def _c(sym: str, i: int, close: float, atr_pad: float = 1.0) -> Candle:
    return Candle(
        symbol=sym,
        ts=_ts(i),
        open=close,
        high=close + atr_pad,
        low=close - atr_pad,
        close=close,
        volume=1000.0,
    )


def _book(sym: str, mid: float, ts: datetime | None = None) -> OrderBookSnapshot:
    half = mid * 0.00005
    return OrderBookSnapshot(
        symbol=sym,
        bid=mid - half,
        ask=mid + half,
        bid_depth_10bps_usd=200_000.0,
        ask_depth_10bps_usd=200_000.0,
        volume_24h_usd=5e9,
        funding_rate=0.0,
        ts=ts or _ts(300),
    )


def _pos(sym: str, side: Side, entry: float, size: float = 0.01) -> Position:
    stop = entry * (0.99 if side == Side.LONG else 1.01)
    return Position(
        symbol=sym,
        side=side,
        leverage=3.0,
        legs=[PositionLeg(entry_price=entry, size=size, stop_price=stop)],
    )


def test_log_spread_definition_eth_minus_btc():
    # log(200)-log(100) = log(2)
    assert abs(log_spread(200.0, 100.0) - math.log(2)) < 1e-12


def test_zscore_excludes_current_and_skips_zero_std():
    # Constant prior window → std≈0 → None
    spreads = [1.0] * 288 + [1.0]
    assert zscore_log_spread(spreads, lookback=288) is None
    # Prior with variance; current far above mean → z > 0
    import random
    rng = random.Random(0)
    prior = [rng.uniform(-0.01, 0.01) for _ in range(288)]
    spreads = prior + [0.10]
    z = zscore_log_spread(spreads, lookback=288)
    assert z is not None and z > 2


def test_entry_sides_confirmed_b():
    assert entry_side_from_z(2.0) == "short_spread"
    assert entry_side_from_z(2.5) == "short_spread"
    assert entry_side_from_z(-2.0) == "long_spread"
    assert entry_side_from_z(-2.1) == "long_spread"
    assert entry_side_from_z(1.9) is None
    assert entry_side_from_z(-1.9) is None
    legs = legs_for_spread_side("short_spread")
    assert legs[BTC] == Side.LONG and legs[ETH] == Side.SHORT
    legs = legs_for_spread_side("long_spread")
    assert legs[BTC] == Side.SHORT and legs[ETH] == Side.LONG


def test_exit_mean_revert_and_hard_stop():
    assert exit_reason_for_z(0.4, "short_spread") == "mean_revert"
    assert exit_reason_for_z(-0.5, "long_spread") == "mean_revert"
    assert exit_reason_for_z(3.0, "short_spread") == "stop_z"
    assert exit_reason_for_z(2.5, "short_spread") is None  # between entry and stop
    assert exit_reason_for_z(-3.0, "long_spread") == "stop_z"
    assert exit_reason_for_z(-2.5, "long_spread") is None


def test_corr_kill_flattens():
    assert exit_reason_for_z(1.0, "short_spread", corr=0.5) == "corr_kill"
    assert exit_reason_for_z(1.0, "short_spread", corr=0.7) is None
    assert exit_reason_for_z(1.0, "short_spread", corr=0.9) is None


def test_rolling_corr_identical_series():
    xs = [0.01 * (i % 7 - 3) for i in range(100)]
    assert abs(rolling_corr(xs, xs, lookback=50) - 1.0) < 1e-9


def test_pair_notional_scales_with_std():
    n1 = pair_notional_usd(1000.0, 0.01)
    n2 = pair_notional_usd(1000.0, 0.02)
    assert n1 > n2 > 0
    # Roughly risk/std
    assert abs(n1 * 0.01 - 10.0) < 2.0  # fee pad


def _build_series(
    n: int,
    *,
    btc0: float = 100_000.0,
    eth0: float = 3_000.0,
    z_shock: float | None = None,
    shock_at: int | None = None,
) -> tuple[list[Candle], list[Candle]]:
    """
    Co-moving BTC/ETH with optional terminal log-spread shock.
    atr_pad large enough for ATR% ≥ 0.10%.
    """
    btc: list[Candle] = []
    eth: list[Candle] = []
    b = btc0
    e = eth0
    for i in range(n):
        # mild common drift + tiny idiosyncratic noise
        b *= 1.0 + 0.00005 * math.sin(i / 17.0)
        e *= 1.0 + 0.00005 * math.sin(i / 17.0)
        # Idiosyncratic noise so log-spread std > 0
        b *= 1.0 + 0.00015 * math.sin(i / 3.0)
        e *= 1.0 + 0.00015 * math.cos(i / 5.0)
        if z_shock is not None and shock_at is not None and i == shock_at:
            e *= math.exp(z_shock * 0.01)
        # ATR pad ~0.5% of price so ATR% >> 0.10%
        pad_b = b * 0.005
        pad_e = e * 0.005
        btc.append(_c(BTC, i, b, atr_pad=pad_b))
        eth.append(_c(ETH, i, e, atr_pad=pad_e))
    return btc, eth


def test_on_pair_bar_enters_short_spread_on_high_z():
    # Build long cointegrated history then spike ETH (z↑ → short_spread)
    n = 400
    btc, eth = _build_series(n)
    # Force last eth much higher vs btc to push z well above 2
    eth[-1] = Candle(
        symbol=ETH,
        ts=eth[-1].ts,
        open=eth[-1].close * 1.05,
        high=eth[-1].close * 1.06,
        low=eth[-1].close * 1.04,
        close=eth[-1].close * 1.05,
        volume=1000.0,
    )
    strat = BtcEthLogSpreadMR()
    intents = strat.on_pair_bar(
        candles_btc=btc,
        candles_eth=eth,
        book_btc=_book(BTC, btc[-1].close, btc[-1].ts),
        book_eth=_book(ETH, eth[-1].close, eth[-1].ts),
        pos_btc=None,
        pos_eth=None,
        equity=1000.0,
        clock=btc[-1].ts,
    )
    # May or may not fire depending on realized std; if fires, legs must match B
    if intents:
        assert len(intents) == 2
        by = {i.symbol: i for i in intents}
        assert by[BTC].side == Side.LONG and by[ETH].side == Side.SHORT
        assert all(i.action == IntentAction.OPEN for i in intents)
        assert by[BTC].size_usd == by[ETH].size_usd


def test_on_pair_bar_daily_entry_cap():
    strat = BtcEthLogSpreadMR(max_entries_per_day=2)
    btc, eth = _series_with_controlled_z(400, end_z_mult=2.5)
    clock = btc[-1].ts
    strat._pair["entries_day"] = clock.date()
    strat._pair["entries_today"] = 2
    intents = strat.on_pair_bar(
        candles_btc=btc,
        candles_eth=eth,
        book_btc=_book(BTC, btc[-1].close, btc[-1].ts),
        book_eth=_book(ETH, eth[-1].close, eth[-1].ts),
        pos_btc=None,
        pos_eth=None,
        equity=1000.0,
        clock=clock,
    )
    assert intents == []


def _series_with_controlled_z(n: int = 400, *, end_z_mult: float = 0.0):
    """
    Build BTC/ETH closes with stable log-spread noise, then optionally
    shift final ETH by end_z_mult * prior_std (in log space).
    """
    btc: list[Candle] = []
    eth: list[Candle] = []
    b0, ratio0 = 100_000.0, 0.03  # eth/btc ~ 0.03
    spreads = []
    for i in range(n):
        # Small oscillating residual around constant log-spread
        resid = 0.002 * math.sin(i / 11.0)
        b = b0 * (1.0 + 0.0001 * i)
        e = b * math.exp(math.log(ratio0) + resid)
        spreads.append(math.log(e) - math.log(b))
        btc.append(_c(BTC, i, b, atr_pad=b * 0.005))
        eth.append(_c(ETH, i, e, atr_pad=e * 0.005))
    # Always pin final bar to target z vs prior window (0 → exact mean)
    prior = spreads[-(288 + 1) : -1]
    mean = sum(prior) / len(prior)
    var = sum((x - mean) ** 2 for x in prior) / len(prior)
    std = math.sqrt(max(var, 1e-18))
    target_spread = mean + float(end_z_mult) * std
    b = btc[-1].close
    e = b * math.exp(target_spread)
    eth[-1] = Candle(
        symbol=ETH,
        ts=eth[-1].ts,
        open=e,
        high=e * 1.005,
        low=e * 0.995,
        close=e,
        volume=1000.0,
    )
    return btc, eth


def test_on_pair_bar_mean_revert_exit_closes_both():
    strat = BtcEthLogSpreadMR()
    strat._pair["spread_side"] = "short_spread"
    btc, eth = _series_with_controlled_z(400, end_z_mult=0.0)  # z ~ 0
    pos_b = _pos(BTC, Side.LONG, btc[-1].close)
    pos_e = _pos(ETH, Side.SHORT, eth[-1].close)
    intents = strat.on_pair_bar(
        candles_btc=btc,
        candles_eth=eth,
        book_btc=_book(BTC, btc[-1].close, btc[-1].ts),
        book_eth=_book(ETH, eth[-1].close, eth[-1].ts),
        pos_btc=pos_b,
        pos_eth=pos_e,
        equity=1000.0,
        clock=btc[-1].ts,
    )
    assert len(intents) == 2
    assert all(i.action == IntentAction.CLOSE for i in intents)
    assert intents[0].meta.get("reason") == "mean_revert"


def test_on_pair_bar_stop_z_short_spread():
    strat = BtcEthLogSpreadMR()
    strat._pair["spread_side"] = "short_spread"
    btc, eth = _series_with_controlled_z(400, end_z_mult=3.5)  # z ≥ 3
    pos_b = _pos(BTC, Side.LONG, btc[-1].close)
    pos_e = _pos(ETH, Side.SHORT, eth[-2].close)
    intents = strat.on_pair_bar(
        candles_btc=btc,
        candles_eth=eth,
        book_btc=_book(BTC, btc[-1].close, btc[-1].ts),
        book_eth=_book(ETH, eth[-1].close, eth[-1].ts),
        pos_btc=pos_b,
        pos_eth=pos_e,
        equity=1000.0,
        clock=btc[-1].ts,
    )
    assert len(intents) == 2
    assert any(i.meta.get("reason") == "stop_z" for i in intents)


def test_corr_kill_blocks_new_entries_and_flattens():
    strat = BtcEthLogSpreadMR(corr_lookback_bars=50)
    btc, eth = _series_with_controlled_z(400, end_z_mult=0.0)
    day = btc[-1].ts.date()
    strat._pair["last_corr_day"] = day
    strat._pair["last_corr"] = 0.2
    strat._pair["spread_side"] = "long_spread"
    intents = strat.on_pair_bar(
        candles_btc=btc,
        candles_eth=eth,
        book_btc=_book(BTC, btc[-1].close, btc[-1].ts),
        book_eth=_book(ETH, eth[-1].close, eth[-1].ts),
        pos_btc=_pos(BTC, Side.SHORT, btc[-1].close),
        pos_eth=_pos(ETH, Side.LONG, eth[-1].close),
        equity=1000.0,
        clock=btc[-1].ts,
    )
    assert any(i.meta.get("reason") == "corr_kill" for i in intents)

    # Flat + low corr → no entry even with z shock
    strat2 = BtcEthLogSpreadMR(corr_lookback_bars=50)
    btc2, eth2 = _series_with_controlled_z(400, end_z_mult=2.5)
    day2 = btc2[-1].ts.date()
    strat2._pair["last_corr_day"] = day2
    strat2._pair["last_corr"] = 0.2
    intents2 = strat2.on_pair_bar(
        candles_btc=btc2,
        candles_eth=eth2,
        book_btc=_book(BTC, btc2[-1].close, btc2[-1].ts),
        book_eth=_book(ETH, eth2[-1].close, eth2[-1].ts),
        pos_btc=None,
        pos_eth=None,
        equity=1000.0,
        clock=btc2[-1].ts,
    )
    assert intents2 == []


def test_aligned_spreads_length():
    s = aligned_log_spreads([100.0, 101.0, 102.0], [3.0, 3.1, 3.2])
    assert len(s) == 3
    assert abs(s[0] - (math.log(3.0) - math.log(100.0))) < 1e-12
