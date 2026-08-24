"""H8b live sizing gate — $1000 floor, undersize-to-fit, no 0.4% global defer."""

from crypto_perp_bot.live.caps import (
    LIVE_CAPS,
    LIVE_GATE_REV,
    LIVE_MAX_LEVERAGE,
    LIVE_MIN_AVAILABLE_MARGIN_TO_ENTER,
    LIVE_MIN_EQUITY_TO_ENTER,
    LIVE_MIN_STOP_PCT,
    LIVE_RISK_PCT,
    LIVE_SIZE_MODEL,
    MIN_1_CONTRACT_NOTIONAL_USD,
    computed_book_flag,
    effective_risk_pct,
    entry_readiness,
    evaluate_live_entry,
    gate_packet_is_current,
    gate_probe_at_min_stop,
    max_notional_for_avail,
    min_stop_margin_no_fee,
    required_margin_for_2pct,
    required_notional_for_2pct,
)

# Toronto RUNNING snapshot ~2026-08-24 21:56 UTC that was still being skipped.
TORONTO_EQUITY = 1076.30
TORONTO_AVAIL = 1076.30
TORONTO_STOP_PCT = 0.00401986773
TORONTO_ENTRY = 100_000.0
TORONTO_STOP = TORONTO_ENTRY * (1.0 - TORONTO_STOP_PCT)


def test_trader_127_floor_at_76_is_historical_only():
    # (76 * 2%) / 0.4% / 3× ≈ 126.67 — reference math, not a live gate.
    assert min_stop_margin_no_fee(76.0) == (76.0 * 0.02 / 0.004) / 3.0
    assert abs(LIVE_MIN_AVAILABLE_MARGIN_TO_ENTER - 126.666666) < 1e-3


def test_04pct_formula_is_always_1667pct_of_equity():
    """The old global margin_need@0.4% is 1.667× equity — always > avail at lev≤3×."""
    eq = 1076.30
    need = min_stop_margin_no_fee(eq)
    assert abs(need - 1793.8333) < 0.01
    assert need > eq


def test_76_defers_even_if_wide_stop_would_fit():
    """Below $1000 floor: no live create_order (even if a wide stop would fit)."""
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
    assert gate.details.get("account_unlocked") is False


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


def test_undersize_to_avail_when_2pct_margin_exceeds_available():
    """Past $1000: 0.4% stop that needs ~$1324 vs avail ~$1076 sizes down, does not skip."""
    entry, stop = 100_000.0, 99_600.0
    eq = 1076.30
    avail = 1076.30
    req = required_margin_for_2pct(eq, entry, stop)
    assert req > avail
    assert 1300.0 < req < 1350.0  # live ~$1324 vs ~$1076
    gate = evaluate_live_entry(
        equity=eq, available_margin=avail, entry=entry, stop=stop
    )
    assert gate.approved is True
    assert gate.status == "sized_to_avail_margin"
    assert gate.size_model == "sized_to_avail_margin"
    assert gate.details.get("can_enter") is True
    assert gate.details.get("account_unlocked") is True
    assert abs(gate.notional_usd - max_notional_for_avail(avail)) < 1e-9
    assert abs(gate.required_margin - avail) < 1e-9
    assert gate.full_2pct_margin == req
    assert gate.risk_pct == LIVE_RISK_PCT
    assert 0.0 < gate.risk_pct_effective < LIVE_RISK_PCT
    assert gate.leverage <= 3.0
    assert abs(
        gate.risk_pct_effective
        - effective_risk_pct(gate.notional_usd, eq, entry, stop)
    ) < 1e-12


def test_toronto_1324_vs_1076_setup_approves_undersize():
    """Exact Toronto replay: required_margin_for_2pct 1323.90 > avail 1076.30 → approve."""
    req = required_margin_for_2pct(TORONTO_EQUITY, TORONTO_ENTRY, TORONTO_STOP)
    full_notional = required_notional_for_2pct(
        TORONTO_EQUITY, TORONTO_ENTRY, TORONTO_STOP
    )
    # The snapshot's own numbers must be the ones we replay.
    assert abs(req - 1323.90) < 0.01
    assert abs(full_notional - 3971.69) < 0.01
    assert req > TORONTO_AVAIL

    gate = evaluate_live_entry(
        equity=TORONTO_EQUITY,
        available_margin=TORONTO_AVAIL,
        entry=TORONTO_ENTRY,
        stop=TORONTO_STOP,
        min_notional_usd=MIN_1_CONTRACT_NOTIONAL_USD,
    )
    contracts = gate.notional_usd / TORONTO_ENTRY
    print(
        "\nTORONTO REPLAY equity=%.2f avail=%.2f stop_pct=%.8f\n"
        "  full 2%%: notional=$%.2f required_margin=$%.2f (> avail → old build skipped)\n"
        "  APPROVED=%s status=%s size_model=%s\n"
        "  sized: contracts=%.6f notional=$%.2f required_margin=$%.2f "
        "leverage=%.1fx eff_risk_pct=%.4f%%"
        % (
            TORONTO_EQUITY,
            TORONTO_AVAIL,
            TORONTO_STOP_PCT,
            full_notional,
            req,
            gate.approved,
            gate.status,
            gate.size_model,
            contracts,
            gate.notional_usd,
            gate.required_margin,
            gate.leverage,
            gate.risk_pct_effective * 100.0,
        )
    )

    assert gate.approved is True
    assert gate.status == "sized_to_avail_margin"
    assert gate.size_model == "sized_to_avail_margin"
    # Sized to available margin at exactly lev 3× — never above.
    assert abs(gate.notional_usd - 3228.90) < 0.01
    assert abs(gate.required_margin - TORONTO_AVAIL) < 1e-9
    assert gate.leverage == LIVE_MAX_LEVERAGE
    assert gate.notional_usd / gate.required_margin <= LIVE_MAX_LEVERAGE + 1e-9
    # Effective risk is under the 2% lock, and 2% itself is untouched.
    assert abs(gate.risk_pct_effective - 0.016259603) < 1e-7
    assert gate.risk_pct_effective < LIVE_RISK_PCT
    assert gate.risk_pct == LIVE_RISK_PCT
    # Above the 0.4% min stop, so min_stop is not what let this through.
    assert gate.stop_pct > LIVE_MIN_STOP_PCT
    assert abs(contracts - 0.032289) < 1e-6
    assert gate.smoke_1_contract is False


def test_toronto_setup_below_min_stop_still_skips():
    """The undersize path must not become a way past min_stop 0.4%."""
    tight = TORONTO_ENTRY * (1.0 - 0.0039)
    gate = evaluate_live_entry(
        equity=TORONTO_EQUITY,
        available_margin=TORONTO_AVAIL,
        entry=TORONTO_ENTRY,
        stop=tight,
        min_notional_usd=MIN_1_CONTRACT_NOTIONAL_USD,
    )
    assert gate.approved is False
    assert gate.status == "stop_too_tight"
    assert LIVE_MIN_STOP_PCT == 0.004


def test_gate_packets_stamp_current_rev_and_model():
    gate = evaluate_live_entry(
        equity=TORONTO_EQUITY,
        available_margin=TORONTO_AVAIL,
        entry=TORONTO_ENTRY,
        stop=TORONTO_STOP,
    )
    packet = gate.to_dict()
    assert packet["gate_rev"] == LIVE_GATE_REV
    assert packet["caps_size_model"] == LIVE_SIZE_MODEL
    assert packet["margin_cap_downsize"] is True
    assert LIVE_CAPS["gate_rev"] == LIVE_GATE_REV
    assert gate_packet_is_current(packet) is True


def test_pre_undersize_skip_packet_is_not_current():
    """The literal Toronto last_gate from the older build must be rejected."""
    stale = {
        "approved": False,
        "status": "skip_insufficient_margin",
        "reason": (
            "required_margin_for_2pct 1323.90 > available 1076.30 "
            "— skip this signal (no margin-cap / no 1.2% undersize)"
        ),
        "size_model": "full_2pct",
    }
    assert gate_packet_is_current(stale) is False
    assert gate_packet_is_current({**stale, "gate_rev": "undersize_to_fit_v1"}) is False
    assert gate_packet_is_current(None) is False
    assert gate_packet_is_current({}) is False


def test_gate_probe_at_min_stop_shows_undersize_without_pending_setup():
    """entry_readiness had size_model=null with no setup; the probe stays numeric."""
    probe = gate_probe_at_min_stop(
        equity=TORONTO_EQUITY, available_margin=TORONTO_AVAIL
    )
    assert probe.approved is True
    assert probe.status == "sized_to_avail_margin"
    assert abs(probe.notional_usd - TORONTO_AVAIL * LIVE_MAX_LEVERAGE) < 1e-9
    assert 0.0 < probe.risk_pct_effective < LIVE_RISK_PCT
    assert probe.details["probe"] is True
    assert probe.details["probe_stop_pct"] == LIVE_MIN_STOP_PCT
    assert probe.details["pending_setup"] is False
    # Below the equity floor the probe must still defer, not undersize.
    low = gate_probe_at_min_stop(equity=76.0, available_margin=76.0)
    assert low.approved is False
    assert low.status == "defer_until_topup"


def test_entry_readiness_size_model_is_never_null():
    no_setup = entry_readiness(equity=TORONTO_EQUITY, available_margin=TORONTO_AVAIL)
    assert no_setup["size_model"] == LIVE_SIZE_MODEL
    assert no_setup["setup_size_model"] is None
    assert no_setup["margin_cap_downsize"] is True
    assert no_setup["gate_rev"] == LIVE_GATE_REV
    with_setup = entry_readiness(
        equity=TORONTO_EQUITY,
        available_margin=TORONTO_AVAIL,
        entry=TORONTO_ENTRY,
        stop=TORONTO_STOP,
    )
    assert with_setup["size_model"] == "sized_to_avail_margin"
    assert with_setup["setup_size_model"] == "sized_to_avail_margin"
    watch = entry_readiness(equity=None, available_margin=None)
    assert watch["size_model"] == LIVE_SIZE_MODEL


def test_computed_book_uses_live_equity_not_hardcoded_76():
    empty = computed_book_flag()
    assert empty["can_enter"] is False
    assert empty["reason"] == "watch_only_no_balance"
    assert empty["equity"] is None
    assert empty["avail"] is None
    assert empty["label"] == "live_fetch_balance"
    assert empty["status"] == "WATCH"
    assert empty["min_1ctr_notional"] == 7.7
    assert empty["smoke_1_contract"] is False
    assert empty["margin_cap"] is False
    assert empty["margin_cap_downsize"] is True
    assert LIVE_CAPS["margin_cap_downsize"] is True
    assert LIVE_CAPS["size_model"] == "full_2pct_prefer_undersize_to_fit"

    blocked = computed_book_flag(76.0, 76.0)
    assert blocked["can_enter"] is False
    assert blocked["reason"] == "defer_until_topup"
    assert blocked["equity"] == 76.0
    assert blocked["status"] == "BLOCKED"

    live = computed_book_flag(1076.30, 1076.30)
    assert live["can_enter"] is True
    assert live["reason"] == "armed_awaiting_signal"
    assert live["equity"] == 1076.30
    assert live["avail"] == 1076.30
    assert live["status"] == "OPEN"
    assert live["account_unlocked"] is True
    assert live["margin_need"] is None


def test_entry_readiness_flag_at_76():
    """Pre-topup book: can_enter=false because equity < $1000."""
    row = entry_readiness(equity=76.0, available_margin=76.0)
    assert row["can_enter"] is False
    assert row["reason"] == "defer_until_topup"
    assert row["avail"] == 76.0
    assert row["equity"] == 76.0
    assert row["equity_floor"] == 1000.0
    assert row["account_unlocked"] is False
    assert row["smoke_1_contract"] is False
    assert row["pending_skip"] is None


def test_entry_readiness_unlocked_at_cleared_deposit():
    """Deposit $1076.30 / avail $1076.30 flat — can_enter true at equity floor $1000."""
    row = entry_readiness(equity=1076.30, available_margin=1076.30)
    assert row["can_enter"] is True
    assert row["reason"] == "armed_awaiting_signal"
    assert row["account_unlocked"] is True
    assert row["equity"] == 1076.30
    assert row["avail"] == 1076.30
    assert row["equity_floor"] == 1000.0
    assert row["smoke_1_contract"] is False
    assert row["pending_skip"] is None
    assert row["margin_need"] is None


def test_entry_readiness_stays_open_when_pending_04pct_does_not_fit():
    """0.4% worst-case must not globally block after top-up."""
    entry, stop = 100_000.0, 99_600.0
    row = entry_readiness(
        equity=1076.30, available_margin=1076.30, entry=entry, stop=stop
    )
    assert row["can_enter"] is True
    assert row["reason"] == "armed_awaiting_signal"
    assert row["pending_skip"] == "sized_to_avail_margin"
    assert row["size_model"] == "sized_to_avail_margin"
    assert float(row["margin_need"]) > 1076.30
    assert 0.0 < float(row["risk_pct_effective"]) < LIVE_RISK_PCT
    # Must not report the 1.667× no-fee figure as a global defer.
    assert row["reason"] != "defer_until_topup"


def test_full_2pct_approved_when_stop_wide_and_account_past_floor():
    entry, stop = 100_000.0, 98_000.0  # 2% stop
    eq, avail = 1076.30, 1076.30
    gate = evaluate_live_entry(
        equity=eq, available_margin=avail, entry=entry, stop=stop
    )
    assert gate.approved is True
    assert gate.status == "approved"
    assert gate.size_model == "full_2pct"
    assert gate.smoke_1_contract is False
    assert gate.notional_usd == required_notional_for_2pct(eq, entry, stop)
    assert gate.required_margin <= avail
    assert gate.details.get("can_enter") is True
    # Must be full 2% model, not a leftover $76 size and not an unnecessary undersize
    assert gate.notional_usd > 200.0
    assert abs(gate.risk_pct_effective - LIVE_RISK_PCT) < 1e-9
    assert gate.notional_usd > max_notional_for_avail(avail) or gate.required_margin <= avail


def test_below_floor_still_defers_does_not_undersize():
    """Below $1000: still defer_until_topup. Undersize-to-fit is not a backdoor."""
    entry, stop = 100_000.0, 99_600.0
    gate = evaluate_live_entry(
        equity=76.0, available_margin=76.0, entry=entry, stop=stop
    )
    assert gate.approved is False
    margin_cap_notional = 76.0 * 3.0
    assert gate.status == "defer_until_topup"
    assert abs(gate.notional_usd - required_notional_for_2pct(76.0, entry, stop)) < 1e-9
    assert gate.notional_usd != margin_cap_notional


def test_skip_when_avail_cannot_fit_min_venue_size():
    """Unlocked account, but avail cannot hold 1 contract at 3× → skip (not smoke)."""
    entry, stop = 100_000.0, 99_600.0
    avail = 1.0  # 1 * 3 = $3 notional < $7.7 min 1ctr
    assert max_notional_for_avail(avail) < MIN_1_CONTRACT_NOTIONAL_USD
    gate = evaluate_live_entry(
        equity=1076.30, available_margin=avail, entry=entry, stop=stop
    )
    assert gate.approved is False
    assert gate.status == "skip_insufficient_margin"
    assert gate.details.get("account_unlocked") is True
    assert gate.smoke_1_contract is False


def test_entry_readiness_skip_below_min_size():
    row = entry_readiness(
        equity=1076.30,
        available_margin=1.0,
        entry=100_000.0,
        stop=99_600.0,
    )
    assert row["can_enter"] is True
    assert row["pending_skip"] == "skip_insufficient_margin"
    assert row["size_model"] == "skip_below_min_size"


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
    ready = entry_readiness(equity=1076.30, available_margin=1076.30, halted=True)
    assert ready["can_enter"] is False
    assert ready["reason"] == "halted"


def test_tight_stop_skipped():
    entry = 100_000.0
    stop = entry * (1.0 - LIVE_MIN_STOP_PCT / 2.0)
    gate = evaluate_live_entry(
        equity=1076.0, available_margin=1076.0, entry=entry, stop=stop
    )
    assert gate.status == "stop_too_tight"
    assert gate.details.get("can_enter") is True
    ready = entry_readiness(
        equity=1076.30, available_margin=1076.30, entry=entry, stop=stop
    )
    assert ready["can_enter"] is True
    assert ready["pending_skip"] == "stop_too_tight"


def test_risk_pct_locked_at_2():
    assert LIVE_RISK_PCT == 0.02
