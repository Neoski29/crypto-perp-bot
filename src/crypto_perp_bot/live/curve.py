"""Live-only phone helpers: fill kind, new-fill cursor, timestamped equity curve.

Does not place orders or talk to the broker. Snapshot/UI only.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping, Optional, Sequence

_EXIT_SIDES = {
    "2",
    "4",
    "close",
    "close_long",
    "closelong",
    "close_short",
    "closeshort",
    "exit",
    "flatten",
    "sell_close",
    "buy_close",
}
_EXIT_WORDS = (
    "flatten",
    "close",
    "exit",
    "reduce-only",
    "reduce_only",
    "reduce only",
)
_FLAG_EXIT = {"1", "true", "yes", "y", "close", "exit", "flatten"}


def _truthy_flag(value: Any) -> bool:
    if value is True:
        return True
    if value is False or value is None:
        return False
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value == 1 and not isinstance(value, float)
    text = str(value).strip().lower()
    return text in _FLAG_EXIT


def classify_fill_kind(fill: Mapping[str, Any] | None) -> str:
    """Entry vs exit from fields already on a live fill row.

    Exit only when the row is clearly a flatten/close. Ambiguous → entry.
    """
    if not fill:
        return "entry"
    if _truthy_flag(fill.get("reduce_only")) or _truthy_flag(fill.get("is_close")):
        return "exit"
    close = fill.get("close")
    if isinstance(close, str) and close.strip().lower() in _FLAG_EXIT:
        return "exit"
    if close is True:
        return "exit"
    for key in ("comment", "remark", "note"):
        text = str(fill.get(key) or "").lower()
        if text and any(word in text for word in _EXIT_WORDS):
            return "exit"
    side = str(fill.get("raw_side") if fill.get("raw_side") not in (None, "") else fill.get("side") or "")
    if side.strip().lower() in _EXIT_SIDES:
        return "exit"
    exit_f = fill.get("exit")
    if isinstance(exit_f, str) and exit_f.strip().lower() in ("exit", "close", "flatten"):
        return "exit"
    kind = str(fill.get("fill_kind") or fill.get("kind") or fill.get("action") or "").strip().lower()
    if kind in ("exit", "close", "flatten"):
        return "exit"
    return "entry"


def fill_stable_key(fill: Mapping[str, Any]) -> str:
    fid = fill.get("id")
    if fid not in (None, ""):
        return f"id:{fid}"
    return "|".join(
        [
            str(fill.get("symbol") or ""),
            str(fill.get("side") or ""),
            str(fill.get("closed_at") or fill.get("opened_at") or ""),
            "" if fill.get("entry") is None else str(fill.get("entry")),
            "" if fill.get("exit") is None else str(fill.get("exit")),
            "" if fill.get("pnl") is None else str(fill.get("pnl")),
        ]
    )


def new_fills_since(
    fills: Sequence[Mapping[str, Any]],
    seen_keys: Optional[set[str]],
) -> tuple[list[Mapping[str, Any]], set[str]]:
    """Detect fills that appeared after the last poll.

    First paint (seen_keys is None): arm the cursor and return no new fills
    so a refresh does not replay history.
    """
    keyed = [(fill_stable_key(f), f) for f in fills]
    keys = {k for k, _ in keyed}
    if seen_keys is None:
        return [], keys
    fresh = [f for k, f in keyed if k not in seen_keys]
    return fresh, seen_keys | keys


def parse_when_ms(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return int(dt.timestamp() * 1000)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        ms = float(value)
        if ms < 1e11:
            ms *= 1000.0
        return int(ms)
    text = str(value).strip()
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def to_iso_utc(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).isoformat()


def normalize_equity_point(raw: Any, *, default_t: Optional[str] = None) -> Optional[dict[str, Any]]:
    """Accept old bare floats and new {t, equity} dicts."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return {"t": default_t, "equity": round(float(raw), 2)}
    if not isinstance(raw, Mapping):
        return None
    eq = raw.get("equity", raw.get("v", raw.get("value")))
    if eq is None:
        return None
    t = raw.get("t", raw.get("ts", raw.get("time")))
    if t in (None, ""):
        t = default_t
    elif isinstance(t, (int, float)) and not isinstance(t, bool):
        t = to_iso_utc(int(t if t > 1e11 else float(t) * 1000.0))
    else:
        ms = parse_when_ms(t)
        t = to_iso_utc(ms) if ms is not None else str(t)
    try:
        return {"t": t, "equity": round(float(eq), 2)}
    except (TypeError, ValueError):
        return None


def point_equity(raw: Any) -> Optional[float]:
    pt = normalize_equity_point(raw)
    return None if pt is None else float(pt["equity"])


def annotate_fill(fill: Mapping[str, Any]) -> dict[str, Any]:
    row = dict(fill)
    row["fill_kind"] = classify_fill_kind(row)
    return row


def _assign_missing_times(points: Sequence[Mapping[str, Any]], end_ms: int) -> list[dict[str, Any]]:
    n = len(points)
    out: list[dict[str, Any]] = []
    for i, raw in enumerate(points):
        t = raw.get("t")
        if not t:
            t = to_iso_utc(end_ms - (n - 1 - i) * 15_000)
        out.append({"t": t, "equity": round(float(raw["equity"]), 2)})
    return out


def build_live_equity_curve(
    *,
    stored: Sequence[Any] | None = None,
    fills: Sequence[Mapping[str, Any]] | None = None,
    day_start: float | None = None,
    live_equity: float | None = None,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Running account path from day-start, closed-fill PnL, samples, and live equity.

    Works while the live loop is paused: does not require new orders.
    """
    clock = now or datetime.now(timezone.utc)
    if clock.tzinfo is None:
        clock = clock.replace(tzinfo=timezone.utc)
    else:
        clock = clock.astimezone(timezone.utc)
    now_iso = clock.isoformat()
    now_ms = int(clock.timestamp() * 1000)
    day_iso = clock.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()

    stored_pts = [p for p in (normalize_equity_point(x) for x in (stored or [])) if p]
    timed_stored = [p for p in stored_pts if p.get("t")]
    untimed_stored = [p for p in stored_pts if not p.get("t")]

    start_eq: Optional[float] = None
    if day_start is not None:
        start_eq = round(float(day_start), 2)
    elif stored_pts:
        start_eq = float(stored_pts[0]["equity"])
    elif live_equity is not None:
        start_eq = round(float(live_equity), 2)

    points: list[dict[str, Any]] = []
    closed: list[tuple[Optional[int], float]] = []
    for fill in fills or []:
        pnl = fill.get("pnl")
        if pnl is None or pnl == "":
            continue
        try:
            pnl_f = float(pnl)
        except (TypeError, ValueError):
            continue
        when = parse_when_ms(fill.get("closed_at") or fill.get("opened_at"))
        closed.append((when, pnl_f))
    closed.sort(key=lambda row: (row[0] is None, row[0] or 0))
    day_ms = parse_when_ms(day_iso)
    if day_start is not None and day_ms is not None:
        # day_start already includes earlier closed PnL — only walk today's fills.
        closed = [(t, p) for t, p in closed if t is None or t >= day_ms]

    if start_eq is not None:
        earliest = next((t for t, _ in closed if t is not None), None)
        if day_start is not None:
            start_t = day_iso
        elif earliest is not None:
            start_t = to_iso_utc(earliest)
        elif timed_stored and timed_stored[0].get("t"):
            start_t = str(timed_stored[0]["t"])
        else:
            start_t = day_iso
        start_ms = parse_when_ms(start_t) or day_ms or now_ms
        events: list[tuple[int, int, str, Optional[float]]] = []
        for when, pnl_f in closed:
            events.append((when if when is not None else now_ms, 1, "fill", pnl_f))
        for sample in timed_stored:
            sample_ms = parse_when_ms(sample.get("t"))
            if sample_ms is None:
                continue
            events.append((sample_ms, 2, "sample", float(sample["equity"])))
        events.sort()
        running = start_eq
        points.append({"t": start_t, "equity": start_eq})
        for event_ms, _rank, kind, value in events:
            if event_ms < start_ms:
                continue
            if kind == "fill":
                running = round(running + float(value or 0), 2)
            else:
                running = round(float(value), 2)
            points.append({"t": to_iso_utc(event_ms), "equity": running})
    elif timed_stored:
        points.extend({"t": str(p["t"]), "equity": float(p["equity"])} for p in timed_stored)
    elif untimed_stored:
        points = _assign_missing_times(untimed_stored, now_ms)

    if live_equity is not None:
        eq = round(float(live_equity), 2)
        last_ms = max((parse_when_ms(p.get("t")) or 0 for p in points), default=0)
        live_ms = max(now_ms, last_ms)
        live_iso = to_iso_utc(live_ms)
        if not points:
            points.append({"t": live_iso, "equity": eq})
        else:
            last_eq = float(points[-1]["equity"])
            if abs(last_eq - eq) >= 0.005:
                points.append({"t": live_iso, "equity": eq})
            elif last_ms == 0 or abs(live_ms - last_ms) > 60_000:
                points.append({"t": live_iso, "equity": eq})

    if any(not p.get("t") for p in points):
        points = _assign_missing_times(points, now_ms)

    points.sort(key=lambda p: parse_when_ms(p.get("t")) or 0)
    out: list[dict[str, Any]] = []
    for p in points:
        equity = round(float(p["equity"]), 2)
        t = str(p["t"])
        if out and out[-1]["t"] == t and abs(out[-1]["equity"] - equity) < 0.005:
            continue
        out.append({"t": t, "equity": equity})
    return out[-200:]
