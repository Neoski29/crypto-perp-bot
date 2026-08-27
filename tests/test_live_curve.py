"""Live-only phone helpers: fill sounds cursor, entry/exit, equity curve."""

from __future__ import annotations

from datetime import datetime, timezone

from crypto_perp_bot.live.curve import (
    annotate_fill,
    build_live_equity_curve,
    classify_fill_kind,
    fill_stable_key,
    new_fills_since,
    normalize_equity_point,
    point_equity,
)


def test_classify_fill_kind_exit_only_when_clear():
    assert classify_fill_kind({"reduce_only": True}) == "exit"
    assert classify_fill_kind({"is_close": True}) == "exit"
    assert classify_fill_kind({"close": True}) == "exit"
    assert classify_fill_kind({"close": "flatten"}) == "exit"
    assert classify_fill_kind({"comment": "dashboard flatten"}) == "exit"
    assert classify_fill_kind({"side": "4"}) == "exit"
    assert classify_fill_kind({"raw_side": "2", "side": "short"}) == "exit"
    assert classify_fill_kind({"side": "close_long"}) == "exit"
    assert classify_fill_kind({"exit": "exit"}) == "exit"
    assert classify_fill_kind({"kind": "flatten"}) == "exit"


def test_classify_fill_kind_ambiguous_is_entry():
    assert classify_fill_kind({}) == "entry"
    assert classify_fill_kind(None) == "entry"
    assert classify_fill_kind({"side": "buy"}) == "entry"
    assert classify_fill_kind({"side": "1"}) == "entry"
    assert classify_fill_kind({"side": "long", "exit": 101_000.0, "pnl": 3.5}) == "entry"
    assert classify_fill_kind({"close": 101_000.0}) == "entry"
    assert classify_fill_kind({"exit": 99_400.0, "entry": 99_000.0}) == "entry"
    assert classify_fill_kind({"comment": ""}) == "entry"


def test_new_fills_first_paint_does_not_replay_history():
    fills = [
        {"id": "old-1", "side": "buy"},
        {"id": "old-2", "reduce_only": True},
    ]
    fresh, seen = new_fills_since(fills, None)
    assert fresh == []
    assert seen == {"id:old-1", "id:old-2"}
    again, seen2 = new_fills_since(fills, seen)
    assert again == []
    assert seen2 == seen


def test_new_fills_detects_entry_then_exit():
    seen = None
    first = [{"id": "en-1", "side": "1", "symbol": "BTCUSDT"}]
    fresh, seen = new_fills_since(first, seen)
    assert fresh == []
    later = first + [{"id": "ex-2", "reduce_only": True, "symbol": "BTCUSDT"}]
    fresh, seen = new_fills_since(later, seen)
    assert [f["id"] for f in fresh] == ["ex-2"]
    assert classify_fill_kind(fresh[0]) == "exit"
    assert classify_fill_kind(first[0]) == "entry"


def test_fill_stable_key_falls_back_without_id():
    row = {
        "symbol": "BTCUSDT",
        "side": "long",
        "closed_at": "2026-08-27T12:00:00+00:00",
        "entry": 100_000.0,
        "exit": 101_000.0,
        "pnl": 3.5,
    }
    key = fill_stable_key(row)
    assert "BTCUSDT" in key
    assert "3.5" in key
    fresh, seen = new_fills_since([row], None)
    assert fresh == []
    clone = dict(row)
    assert new_fills_since([clone], seen)[0] == []
    moved = dict(row, pnl=4.0)
    assert [f["pnl"] for f in new_fills_since([moved], seen)[0]] == [4.0]


def test_normalize_old_float_and_timestamped_points():
    old = normalize_equity_point(1076.3)
    assert old == {"t": None, "equity": 1076.3}
    stamped = normalize_equity_point({"t": "2026-08-27T15:00:00+00:00", "equity": 1076.3})
    assert stamped["equity"] == 1076.3
    assert "2026-08-27T15:00:00" in stamped["t"]
    assert point_equity({"t": 1_724_000_000_000, "equity": 1000}) == 1000.0


def test_reconstruct_curve_from_fills_and_equity():
    now = datetime(2026, 8, 27, 15, 0, tzinfo=timezone.utc)
    curve = build_live_equity_curve(
        stored=[1000.0, 1005.0],
        fills=[
            {"id": "a", "pnl": 3.5, "closed_at": "2026-08-27T12:00:00+00:00"},
            {"id": "b", "pnl": -1.0, "closed_at": "2026-08-27T13:00:00+00:00"},
        ],
        day_start=1000.0,
        live_equity=1076.3,
        now=now,
    )
    assert curve[0]["equity"] == 1000.0
    assert curve[0]["t"]
    assert any(p["equity"] == 1003.5 for p in curve)
    assert any(p["equity"] == 1002.5 for p in curve)
    assert curve[-1]["equity"] == 1076.3
    assert "2026-08-27T15:00:00" in curve[-1]["t"]
    assert all("t" in p and "equity" in p for p in curve)


def test_paused_known_equity_is_not_empty():
    now = datetime(2026, 8, 27, 15, 0, tzinfo=timezone.utc)
    one = build_live_equity_curve(
        stored=[],
        fills=[],
        day_start=None,
        live_equity=1076.3,
        now=now,
    )
    assert len(one) >= 1
    assert one[-1]["equity"] == 1076.3
    assert one[-1]["t"]

    flat = build_live_equity_curve(
        stored=[],
        fills=[],
        day_start=1076.3,
        live_equity=1076.3,
        now=now,
    )
    assert flat[0]["equity"] == 1076.3
    assert flat[-1]["equity"] == 1076.3
    assert len(flat) >= 1


def test_stored_samples_do_not_rewind_fill_path():
    now = datetime(2026, 8, 27, 17, 0, tzinfo=timezone.utc)
    curve = build_live_equity_curve(
        stored=[
            {"t": "2026-08-27T00:00:00+00:00", "equity": 1000.0},
            {"t": "2026-08-27T15:00:00+00:00", "equity": 1076.3},
        ],
        fills=[
            {"id": "a", "pnl": 3.5, "closed_at": "2026-08-27T09:30:00+00:00"},
            {"id": "b", "pnl": 12.5, "closed_at": "2026-08-27T16:20:00+00:00"},
        ],
        day_start=1000.0,
        live_equity=1088.8,
        now=now,
    )
    equities = [p["equity"] for p in curve]
    assert 1076.3 in equities
    after = equities[equities.index(1076.3) :]
    assert all(e >= 1076.29 for e in after)
    assert curve[-1]["equity"] == 1088.8


def test_annotate_fill_adds_kind():
    row = annotate_fill({"id": "x", "reduce_only": True, "side": "sell"})
    assert row["fill_kind"] == "exit"
    row2 = annotate_fill({"id": "y", "side": "buy"})
    assert row2["fill_kind"] == "entry"
