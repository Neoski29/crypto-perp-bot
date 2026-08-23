"""H8b live sizing gate — full 2% only, defer_until_topup, no margin-cap."""

from crypto_perp_bot.live.caps import (
    LIVE_MIN_AVAILABLE_MARGIN_TO_ENTER,
    LIVE_MIN_EQUITY_TO_ENTER,
    LIVE_MIN_STOP_PCT,
    LIVE_RISK_PCT,
    entry_readiness,
    evaluate_live_entry,
    min_stop_margin_no_fee,
    required_margin_for_2pct,
    required_notional_for_2pct,
)


def test_trader_127_floor_at_76():
    # (76 * 2%) / 0.4% / 3× ≈ 126.67
    assert min_stop_margin_no_fee(76.0) == (76.0 * 0.02 / 0.004) / 3.0
    assert abs(LIVE_MIN_AVAILABLE_MARGIN_TO_ENTER - 126.666666) < 1e-3


def test_76_defers_even_if_wide_stop_would_fit():
    """Override: do not place ~$76 entries at all (no 1.2% margin-cap)."""
    entry, stop = 100_000.0, 98_000.0  # 2% stop — 2% risk would fit $76
    req = required_margin_for_2pct(76.0, entry, stop)
    assert req < 76.0  # would fit if we only used the per-trade check
    gate = evaluate_live_entry(
        equity=76.0,
        available_margin=76.0,
        entry=entry,
        stop=stop,
    )
    assert gate.approved is False
    assert gate.status == "defer_until_topup"
    assert "1000" in gate.reason
    assert gate.details.get("can_enter") is False
    assert abs(float(gate.details.get("margin_need")) - 126.67) < 0.1


def test_04pct_stop_at_76_needs_about_127_no_fee():
    assert abs(min_stop_margin_no_fee(76.0) - 126.67) < 0.05


def test_required_margin_includes_fees():
    entry, stop = 100_000.0, 99_600.0  # 0.4%
    m = required_margin_for_2pct(76.0, entry, stop)
    # With 14 bp RT fees, denom=0.0054 → notional=1.52/0.0054 → margin≈93.83
    assert 90.0 < m < 100.0
    n = required_notional_for_2pct(76.0, entry, stop)
    assert n == m * 3.0


def test_do_not_assume_topup_until_balance_shows():
    gate = evaluate_live_entry(
        equity=None,
        available_margin=None,
        entry=100_000.0,
        stop=99_000.0,
    )
    assert gate.approved is False
    assert gate.status == "watch_only_no_balance"
    assert "top-up" in gate.reason.lower() or "topup" in gate.reason.lower() or "assume" in gate.reason.lower()


def test_equity_floor_999_still_defers():
    gate = evaluate_live_entry(
        equity=999.0,
        available_margin=999.0,
        entry=100_000.0,
        stop=98_000.0,
    )
    assert gate.status == "defer_until_topup"
    assert gate.approved is False
    assert LIVE_MIN_EQUITY_TO_ENTER == 1000.0


def test_per_trade_defer_when_2pct_margin_exceeds_available():
    # Past $1000 floor, a 0.4% stop still needs ~1.67× equity as isolated margin.
    entry, stop = 100_000.0, 99_600.0
    eq = 1076.0
    avail = 1076.0
    req = required_margin_for_2pct(eq, entry, stop)
    assert req > avail
    gate = evaluate_live_entry(
        equity=eq, available_margin=avail, entry=entry, stop=stop
    )
    assert gate.status == "defer_until_topup"
    assert gate.approved is False
    assert abs(gate.required_margin - req) < 1e-9


def test_computed_book_flag_always_blocked():
    from crypto_perp_bot.live.caps import computed_book_flag

    flag = computed_book_flag()
    assert flag["can_enter"] is False
    assert flag["reason"] == "defer_until_topup"
    assert flag["status"] == "BLOCKED"
    assert flag["equity"] == 76.0
    assert flag["avail"] == 76.0
    assert abs(float(flag["margin_need"]) - 126.67) < 0.1
    assert flag["margin_need_rounded"] == 127.0
    assert flag["min_1ctr_notional"] == 7.7
    assert flag["smoke_1_contract"] is False
    assert flag["margin_cap"] is False
    assert "BLOCKED" in flag["note"]
    assert "7.7" in flag["note"]


def test_entry_readiness_flag_at_76():
    """Dashboard/PR flag: can_enter=false, margin_need≈127, avail≈76."""
    row = entry_readiness(equity=76.0, available_margin=76.0)
    assert row["can_enter"] is False
    assert row["reason"] == "defer_until_topup"
    assert abs(float(row["margin_need"]) - 126.67) < 0.1
    assert row["avail"] == 76.0
    assert row["equity_floor"] == 1000.0
    assert row["smoke_1_contract"] is False


def test_full_2pct_approved_when_stop_wide_and_account_past_floor():
    entry, stop = 100_000.0, 98_000.0  # 2% stop
    eq, avail = 1076.0, 1076.0
    gate = evaluate_live_entry(
        equity=eq, available_margin=avail, entry=entry, stop=stop
    )
    assert gate.approved is True
    assert gate.status == "approved"
    assert gate.smoke_1_contract is False
    assert gate.notional_usd == required_notional_for_2pct(eq, entry, stop)
    assert gate.required_margin <= avail
    # Must be full 2% model, not a leftover $76 size
    assert gate.notional_usd > 200.0


def test_never_downsize_to_margin_cap():
    """If 2% does not fit, we skip — we do not return a smaller notional."""
    entry, stop = 100_000.0, 99_600.0
    gate = evaluate_live_entry(
        equity=76.0, available_margin=76.0, entry=entry, stop=stop
    )
    assert gate.approved is False
    # A margin-cap size would be 76*3=228 notional (~1.2% risk at 0.4%).
    margin_cap_notional = 76.0 * 3.0
    assert gate.status == "defer_until_topup"
    assert abs(gate.notional_usd - required_notional_for_2pct(76.0, entry, stop)) < 1e-9
    # Gate still reports the *full* 2% notional, not the margin-cap toy size.
    assert gate.notional_usd != margin_cap_notional


def test_smoke_1_contract_off_by_default():
    gate = evaluate_live_entry(
        equity=1076.0,
        available_margin=1076.0,
        entry=100_000.0,
        stop=98_000.0,
        min_notional_usd=50_000.0,
        one_contract_notional=10.0,
        min_contract_margin=4.0,
        allow_smoke_1_contract=False,
    )
    assert gate.approved is False
    assert gate.status == "skip_min_notional"


def test_smoke_1_contract_only_with_flag_and_risk_ok():
    gate = evaluate_live_entry(
        equity=1076.0,
        available_margin=1076.0,
        entry=100_000.0,
        stop=98_000.0,
        min_notional_usd=50_000.0,
        one_contract_notional=10.0,
        one_contract_risk_pct=0.001,
        min_contract_margin=4.0,
        allow_smoke_1_contract=True,
    )
    assert gate.approved is True
    assert gate.status == "smoke_1_contract"
    assert gate.smoke_1_contract is True


def test_smoke_flag_does_not_force_over_2pct_risk():
    gate = evaluate_live_entry(
        equity=1076.0,
        available_margin=1076.0,
        entry=100_000.0,
        stop=98_000.0,
        min_notional_usd=50_000.0,
        one_contract_notional=10.0,
        one_contract_risk_pct=0.05,
        allow_smoke_1_contract=True,
    )
    assert gate.approved is False
    assert gate.status == "skip_min_notional"


def test_halt_and_max_one_per_day():
    kwargs = dict(equity=1076.0, available_margin=1076.0, entry=100_000.0, stop=98_000.0)
    assert evaluate_live_entry(**kwargs, halted=True).status == "halted"
    assert evaluate_live_entry(**kwargs, entries_today=1).status == "max_1_per_utc_day"


def test_tight_stop_skipped():
    entry = 100_000.0
    stop = entry * (1.0 - LIVE_MIN_STOP_PCT / 2.0)
    gate = evaluate_live_entry(
        equity=1076.0, available_margin=1076.0, entry=entry, stop=stop
    )
    assert gate.status == "stop_too_tight"


def test_risk_pct_locked_at_2():
    assert LIVE_RISK_PCT == 0.02
