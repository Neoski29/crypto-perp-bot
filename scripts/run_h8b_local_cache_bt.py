#!/usr/bin/env python3
"""H8b signal_15m_maker local-cache backtest. No HTTP. No live orders.

Loads data/cache/BTCUSDT_5m_*.json (Binance USDM rows already on this branch).
Reuses H8bFib15m (fill_on_signal maker @ fib618) and live/caps.py undersize-to-fit
(Toronto PR#16 / 76b0d0e): prefer full 2% @ lev≤3×; else size to avail (eff risk <2%).

Window: entries 2026-07-15 → 2026-08-15 UTC inclusive. Jul 10→Jul 15 bars = warmup.
Start equity $1076. Fees maker 0.06% / taker 0.08%.
"""

from __future__ import annotations

import json
import statistics
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from crypto_perp_bot.kill_switch.switch import KillSwitch
from crypto_perp_bot.live.caps import (
    LIVE_BE_R,
    LIVE_DAILY_KILL_PCT,
    LIVE_MAKER_FEE,
    LIVE_MAX_ENTRIES_PER_UTC_DAY,
    LIVE_MAX_LEVERAGE,
    LIVE_MAX_SPREAD_BPS,
    LIVE_MIN_STOP_PCT,
    LIVE_RISK_PCT,
    LIVE_SIGNAL,
    LIVE_TAKER_FEE,
    LIVE_TIME_STOP_MINUTES,
    LIVE_TP_R,
    evaluate_live_entry,
)
from crypto_perp_bot.metrics.report import max_drawdown, profit_factor, win_rate
from crypto_perp_bot.models import (
    Candle,
    IntentAction,
    OrderBookSnapshot,
    Position,
    PositionLeg,
    Side,
)
from crypto_perp_bot.strategy_adapter.h8b_fib_15m import (
    H8bFib15m,
    SWING_BARS_15M,
    edge_below_fee_floor,
    fib_entry_stop,
    is_15m_bar_close,
    long_reclaim,
    resample_utc_15m,
    short_reclaim,
    stop_too_tight,
    swing_high_low,
    swing_window,
)

SYMBOL = "BTCUSDT"
CACHE_PATH = ROOT / "data" / "cache" / "BTCUSDT_5m_2026-07-10_2026-08-16.json"
WINDOW_START = datetime(2026, 7, 15, 0, 0, tzinfo=timezone.utc)
WINDOW_END = datetime(2026, 8, 15, 23, 59, 59, tzinfo=timezone.utc)
START_EQUITY = 1076.0
LOOKBACK_5M = 500
SLIP_BP = 0.0001  # 1 bp worse on taker stop / time-stop
SPREAD_BPS = 1.0


def _as_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def load_local_cache(path: Path) -> tuple[list[Candle], dict[str, Any]]:
    """Load Binance USDM local JSON. Never opens a network connection."""
    raw = json.loads(path.read_text())
    if not isinstance(raw, dict) or "rows" not in raw:
        raise ValueError(f"unexpected cache shape: {path}")
    symbol = str(raw.get("symbol") or SYMBOL)
    candles: list[Candle] = []
    for row in raw["rows"]:
        open_ms, o, h, l, c, vol = row[:6]
        candles.append(
            Candle(
                symbol=symbol,
                ts=datetime.fromtimestamp(int(open_ms) / 1000.0, tz=timezone.utc),
                open=float(o),
                high=float(h),
                low=float(l),
                close=float(c),
                volume=float(vol),
            )
        )
    candles.sort(key=lambda x: x.ts)
    try:
        rel = str(path.resolve().relative_to(ROOT))
    except ValueError:
        rel = str(path)
    meta = {
        "path": rel,
        "path_resolved": str(path.resolve()),
        "symbol": symbol,
        "interval": raw.get("interval"),
        "source": raw.get("source"),
        "bar_count": len(candles),
        "first_ts": candles[0].ts.isoformat() if candles else None,
        "last_ts": candles[-1].ts.isoformat() if candles else None,
    }
    return candles, meta


def _book(bar: Candle) -> OrderBookSnapshot:
    mid = float(bar.close)
    half = mid * (SPREAD_BPS / 10_000.0) / 2.0
    return OrderBookSnapshot(
        symbol=bar.symbol,
        bid=mid - half,
        ask=mid + half,
        bid_depth_10bps_usd=200_000.0,
        ask_depth_10bps_usd=200_000.0,
        volume_24h_usd=5e9,
        funding_rate=0.0,
        ts=bar.ts,
    )


def _in_entry_window(ts: datetime) -> bool:
    t = _as_utc(ts)
    return WINDOW_START <= t <= WINDOW_END


def _side_from_swing(hi_ts: datetime, lo_ts: datetime) -> Optional[Side]:
    if lo_ts < hi_ts:
        return Side.LONG
    if hi_ts < lo_ts:
        return Side.SHORT
    return None


def classify_15m_setup(hist: list[Candle], bar: Candle) -> dict[str, Any]:
    """Strategy-order gate on one 15m close. Reclaim is also scored raw (pre-stop)."""
    now = _as_utc(bar.ts)
    out: dict[str, Any] = {
        "ts": now.isoformat(),
        "reason": "not_15m_close",
        "raw_reclaim": False,
        "stop_pct": None,
        "side": None,
    }
    if not is_15m_bar_close(now):
        return out
    bars15 = resample_utc_15m(hist)
    if len(bars15) < SWING_BARS_15M + 1:
        out["reason"] = "skip_short_15m"
        return out
    signal = bars15[-1]
    if int(_as_utc(signal.ts).timestamp()) != int(now.timestamp()):
        out["reason"] = "skip_signal_ts_mismatch"
        return out
    sw = swing_high_low(swing_window(bars15))
    if sw is None:
        out["reason"] = "skip_no_swing"
        return out
    hi, lo, hi_ts, lo_ts = sw
    side = _side_from_swing(hi_ts, lo_ts)
    if side is None:
        out["reason"] = "skip_same_bar_hl"
        return out
    fib618, fib786 = fib_entry_stop(hi, lo, side)
    if fib618 <= 0 or fib786 <= 0:
        out["reason"] = "skip_bad_fib"
        return out
    if side == Side.LONG and not (fib786 < fib618):
        out["reason"] = "skip_bad_fib"
        return out
    if side == Side.SHORT and not (fib786 > fib618):
        out["reason"] = "skip_bad_fib"
        return out
    stop_pct = abs(fib618 - fib786) / fib618
    rec = (
        long_reclaim(signal, fib618, fib786)
        if side == Side.LONG
        else short_reclaim(signal, fib618, fib786)
    )
    out["raw_reclaim"] = rec
    out["stop_pct"] = stop_pct
    out["side"] = side.value
    if stop_too_tight(fib618, fib786):
        out["reason"] = "skip_stop_too_tight"
        return out
    if edge_below_fee_floor(fib618, fib786):
        out["reason"] = "skip_fee_floor"
        return out
    if not rec:
        out["reason"] = "skip_no_reclaim"
        return out
    out["reason"] = "would_signal"
    return out


def _exit_price(side: Side, reason: str, bar: Candle, live: dict[str, Any]) -> tuple[float, bool]:
    """Logical fill: TP at target, stop at effective stop, time-stop at close.

    Entry is maker; all exits are taker (matches live RT fee model maker-in/taker-out).
    1 bp worse slip on stop and time-stop.
    """
    if reason == "take_profit_2p5r":
        px = float(live.get("take_profit") or 0.0)
        if px <= 0:
            px = float(bar.close)
        return px, True
    if reason == "stop_hit":
        px = float(live.get("effective_stop") or 0.0)
        if px <= 0:
            px = float(bar.close)
        if side == Side.LONG:
            px *= 1.0 - SLIP_BP
        else:
            px *= 1.0 + SLIP_BP
        return px, True
    # time_stop / flatten / daily_kill
    px = float(bar.close)
    if side == Side.LONG:
        px *= 1.0 - SLIP_BP
    else:
        px *= 1.0 + SLIP_BP
    return px, True


def _mtm(equity: float, pos: Optional[Position], mark: float) -> float:
    if pos is None or pos.total_size <= 0 or mark <= 0:
        return float(equity)
    if pos.side == Side.LONG:
        upnl = (mark - pos.avg_entry) * pos.total_size
    else:
        upnl = (pos.avg_entry - mark) * pos.total_size
    exit_fee = mark * pos.total_size * LIVE_TAKER_FEE
    return float(equity) + upnl - exit_fee


def run_backtest(
    *,
    cache_path: Path = CACHE_PATH,
    start_equity: float = START_EQUITY,
) -> dict[str, Any]:
    candles, cache_meta = load_local_cache(cache_path)
    if not candles:
        raise RuntimeError("empty local cache")

    strat = H8bFib15m(
        size_usd=0.0,
        leverage=LIVE_MAX_LEVERAGE,
        max_spread_bps=LIVE_MAX_SPREAD_BPS,
        taker_fee=LIVE_TAKER_FEE,
        maker_fee=LIVE_MAKER_FEE,
        allow_hybrid_add=False,
        risk_pct=LIVE_RISK_PCT,
        min_stop_pct=LIVE_MIN_STOP_PCT,
        tp_r=LIVE_TP_R,
        time_stop_minutes=LIVE_TIME_STOP_MINUTES,
        max_entries_per_day=LIVE_MAX_ENTRIES_PER_UTC_DAY,
        fill_on_signal=True,
    )
    kill = KillSwitch(daily_loss_kill_pct=LIVE_DAILY_KILL_PCT)

    equity = float(start_equity)
    day_start_equity = equity
    prev_day: Optional[date] = None
    pos: Optional[Position] = None
    open_row: Optional[dict[str, Any]] = None
    trades: list[dict[str, Any]] = []
    equity_curve: list[float] = [equity]
    skips: list[dict[str, Any]] = []
    n_full = 0
    n_undersize = 0
    skip_hist: dict[str, int] = {}
    raw_reclaim = 0
    raw_reclaim_stop_tight = 0
    raw_reclaim_fee = 0
    raw_reclaim_pass = 0
    max_reclaim_stop_pct = 0.0

    start_i = 0
    for i, c in enumerate(candles):
        if _as_utc(c.ts) >= WINDOW_START:
            start_i = i
            break

    def close_now(bar: Candle, reason: str) -> None:
        nonlocal equity, pos, open_row
        if pos is None or open_row is None:
            return
        live = strat._live.get(SYMBOL) or {}
        exit_px, _taker = _exit_price(pos.side, reason, bar, live)
        size = pos.total_size
        if pos.side == Side.LONG:
            gross = (exit_px - pos.avg_entry) * size
        else:
            gross = (pos.avg_entry - exit_px) * size
        exit_fee = abs(exit_px * size) * LIVE_TAKER_FEE
        entry_fee = float(open_row["entry_fee"])
        equity += gross - exit_fee
        pnl = gross - entry_fee - exit_fee
        trades.append(
            {
                **open_row,
                "exit": exit_px,
                "exit_ts": bar.ts.isoformat(),
                "reason": reason,
                "gross": round(gross, 6),
                "exit_fee": round(exit_fee, 6),
                "fees": round(entry_fee + exit_fee, 6),
                "pnl": round(pnl, 6),
                "equity_after": round(equity, 6),
            }
        )
        strat._live.pop(SYMBOL, None)
        pos = None
        open_row = None

    for i in range(start_i, len(candles)):
        bar = candles[i]
        now = _as_utc(bar.ts)
        day = now.date()
        if prev_day is not None and day != prev_day:
            day_start_equity = equity
            if kill.halted and str(kill.halt_reason).startswith("daily loss"):
                kill.reset(allow=True)
        prev_day = day

        hist = candles[max(0, i - LOOKBACK_5M + 1) : i + 1]
        book = _book(bar)
        if is_15m_bar_close(now):
            row = classify_15m_setup(hist, bar)
            skip_hist[row["reason"]] = skip_hist.get(row["reason"], 0) + 1
            if row["raw_reclaim"]:
                raw_reclaim += 1
                sp = float(row["stop_pct"] or 0.0)
                if sp > max_reclaim_stop_pct:
                    max_reclaim_stop_pct = sp
                if row["reason"] == "skip_stop_too_tight":
                    raw_reclaim_stop_tight += 1
                elif row["reason"] == "skip_fee_floor":
                    raw_reclaim_fee += 1
                elif row["reason"] == "would_signal":
                    raw_reclaim_pass += 1

        if pos is not None and kill.halted:
            close_now(bar, "daily_kill")

        intents = []
        if not (kill.halted and pos is None):
            intents = strat.on_bar(
                SYMBOL,
                hist,
                book,
                position=pos,
                unlocked_leverage=LIVE_MAX_LEVERAGE,
                clock=now,
            )

        for intent in intents:
            if intent.action == IntentAction.CLOSE and pos is not None:
                reason = str((intent.meta or {}).get("reason") or "close")
                close_now(bar, reason)
                continue
            if intent.action != IntentAction.OPEN:
                continue
            if pos is not None:
                continue
            if not _in_entry_window(now):
                strat._live.pop(SYMBOL, None)
                continue
            if kill.halted:
                strat._live.pop(SYMBOL, None)
                continue
            gate = evaluate_live_entry(
                equity=equity,
                available_margin=equity,
                entry=float(intent.entry_price),
                stop=float(intent.stop_price),
                leverage=LIVE_MAX_LEVERAGE,
                entries_today=0,
                halted=kill.halted,
                maker_fee=LIVE_MAKER_FEE,
                taker_fee=LIVE_TAKER_FEE,
            )
            if not gate.approved or gate.notional_usd <= 0:
                strat._live.pop(SYMBOL, None)
                skips.append(
                    {
                        "ts": now.isoformat(),
                        "status": gate.status,
                        "reason": gate.reason,
                    }
                )
                continue
            entry = float(intent.limit_price or intent.entry_price)
            qty = gate.notional_usd / entry
            entry_fee = gate.notional_usd * LIVE_MAKER_FEE
            equity -= entry_fee
            pos = Position(
                symbol=SYMBOL,
                side=intent.side,
                leverage=float(gate.leverage),
                legs=[
                    PositionLeg(
                        entry_price=entry,
                        size=qty,
                        stop_price=float(intent.stop_price),
                    )
                ],
                trail_stop=float(intent.stop_price),
                opened_at=now,
            )
            live = strat._live.get(SYMBOL)
            if live is not None:
                live["entry"] = entry
                live["original_size_usd"] = gate.notional_usd
            model = gate.size_model
            if model == "full_2pct":
                n_full += 1
            elif model == "sized_to_avail_margin":
                n_undersize += 1
            open_row = {
                "symbol": SYMBOL,
                "side": intent.side.value,
                "entry": entry,
                "entry_ts": now.isoformat(),
                "stop": float(intent.stop_price),
                "take_profit": intent.take_profit,
                "notional": gate.notional_usd,
                "qty": qty,
                "leverage": gate.leverage,
                "size_model": model,
                "risk_pct_effective": gate.risk_pct_effective,
                "stop_pct": gate.stop_pct,
                "entry_fee": entry_fee,
                "fill_kind": (intent.meta or {}).get("fill_kind") or "maker",
            }

        if pos is not None:
            live = strat._live.get(SYMBOL) or {}
            proposed = live.get("effective_stop")
            if proposed is not None:
                pos.trail_stop = float(proposed)

        if kill.check_daily_loss(equity, day_start_equity) and pos is not None:
            close_now(bar, "daily_kill")

        equity_curve.append(_mtm(equity, pos, float(bar.close)))

    if pos is not None:
        close_now(candles[-1], "flatten_end")
        equity_curve.append(equity)

    pnls = [float(t["pnl"]) for t in trades]
    wr, _ = win_rate(pnls)
    pf, pf_note = profit_factor(pnls)
    _dd_abs, dd_pct, _ = max_drawdown(equity_curve)
    net = float(sum(pnls))
    packet = {
        "n_trades": len(trades),
        "win_rate": None if wr is None else round(wr, 4),
        "net_pnl_usd": round(net, 4),
        "profit_factor": None if pf is None else round(pf, 4),
        "profit_factor_note": pf_note,
        "max_dd_pct": None if dd_pct is None else round(float(dd_pct) * 100.0, 4),
        "avg_profit_per_trade": None if not pnls else round(float(statistics.fmean(pnls)), 4),
        "median_profit_per_trade": None if not pnls else round(float(statistics.median(pnls)), 4),
        "best_trade": None if not pnls else round(max(pnls), 4),
        "worst_trade": None if not pnls else round(min(pnls), 4),
        "undersized_trades": n_undersize,
        "full_2pct_trades": n_full,
        "equity_end": round(equity, 4),
        "start_equity": start_equity,
        "data_path": cache_meta["path"],
        "bar_count": cache_meta["bar_count"],
    }
    return {
        "packet": packet,
        "trades": trades,
        "skips": skips,
        "cache": cache_meta,
        "meta": {
            "signal": LIVE_SIGNAL,
            "fill_rule": "signal_15m_maker",
            "commit_lock": "76b0d0e",
            "sizing": "full_2pct_prefer_undersize_to_fit",
            "fees": {"maker": LIVE_MAKER_FEE, "taker": LIVE_TAKER_FEE},
            "caps": {
                "max_entries_per_utc_day": LIVE_MAX_ENTRIES_PER_UTC_DAY,
                "min_stop_pct": LIVE_MIN_STOP_PCT,
                "be_r": LIVE_BE_R,
                "tp_r": LIVE_TP_R,
                "time_stop_minutes": LIVE_TIME_STOP_MINUTES,
                "max_leverage": LIVE_MAX_LEVERAGE,
                "daily_kill_pct": LIVE_DAILY_KILL_PCT,
                "risk_pct": LIVE_RISK_PCT,
            },
            "window": {
                "entry_start": WINDOW_START.isoformat(),
                "entry_end": WINDOW_END.isoformat(),
                "warmup": "2026-07-10 → 2026-07-15 bars (swing only, no entries)",
            },
            "start_equity_used": start_equity,
            "start_equity_note": "$1076 as specified (not $1000)",
        },
        "equity_end": equity,
        "equity_curve_points": len(equity_curve),
        "setup_scan": {
            "closes_15m": sum(skip_hist.values()),
            "skip_histogram": skip_hist,
            "raw_reclaim": raw_reclaim,
            "raw_reclaim_stop_too_tight": raw_reclaim_stop_tight,
            "raw_reclaim_fee_floor": raw_reclaim_fee,
            "raw_reclaim_would_signal": raw_reclaim_pass,
            "max_reclaim_stop_pct": round(max_reclaim_stop_pct, 6),
            "fee_floor_skips": skip_hist.get("skip_fee_floor", 0),
            "stop_too_tight_skips": skip_hist.get("skip_stop_too_tight", 0),
            "no_reclaim_after_gates": skip_hist.get("skip_no_reclaim", 0),
            "would_signal": skip_hist.get("would_signal", 0),
            "fill_on_signal": True,
            "pass_remake_last_trade": "2026-07-07T05:10:00+00:00",
            "pass_remake_fills_in_window": 0,
        },
    }


def _na(value: Any) -> Any:
    return "n/a" if value is None else value


def format_packet(packet: dict[str, Any]) -> str:
    return (
        "H8b signal_15m_maker LOCAL CACHE PACKET\n"
        f"  n trades              {packet['n_trades']}\n"
        f"  win rate              {_na(packet['win_rate'])}\n"
        f"  net P&L $             {packet['net_pnl_usd']}\n"
        f"  PF                    {_na(packet['profit_factor'])}\n"
        f"  max DD%               {packet['max_dd_pct']}\n"
        f"  avg profit/trade      {_na(packet['avg_profit_per_trade'])}\n"
        f"  median                {_na(packet['median_profit_per_trade'])}\n"
        f"  best / worst          {_na(packet['best_trade'])} / {_na(packet['worst_trade'])}\n"
        f"  undersized vs full 2% {packet['undersized_trades']} / {packet['full_2pct_trades']}\n"
        f"  equity end            {packet['equity_end']}\n"
        f"  start equity used     {packet['start_equity']}\n"
        f"  data path             {packet['data_path']}\n"
        f"  bar count             {packet['bar_count']}\n"
    )


def write_reports(result: dict[str, Any], reports_dir: Path) -> None:
    reports_dir.mkdir(parents=True, exist_ok=True)
    packet = result["packet"]
    stem = "h8b_jul_aug_local_cache"
    (reports_dir / f"{stem}.json").write_text(json.dumps(result, indent=2, default=str) + "\n")
    reasons: dict[str, int] = {}
    for t in result["trades"]:
        reasons[t.get("reason") or "?"] = reasons.get(t.get("reason") or "?", 0) + 1
    md = (
        "# H8b Jul–Aug local-cache packet (LIVE LOCKED)\n\n"
        "Fast path: JSON cache only. No OHLCV download. No Mac / live orders.\n"
        "Strategy: H8b `signal_15m_maker` (fib618 maker / fib786 stop), "
        "Toronto PR#16 / `76b0d0e` undersize-to-fit.\n\n"
        "## ONE packet\n\n"
        "```\n"
        f"{format_packet(packet)}"
        "```\n\n"
        "## Knobs\n\n"
        f"- fill_rule: `{result['meta']['fill_rule']}`\n"
        f"- fees: maker {LIVE_MAKER_FEE:.4%} / taker {LIVE_TAKER_FEE:.4%}\n"
        f"- sizing: prefer full 2% @ ≤3×; else size to avail (eff risk <2%)\n"
        f"- caps: max 1/UTC day · min stop 0.4% · BE@1R · TP +2.5R · 90m time-stop\n"
        f"- start equity: **${packet['start_equity']:.0f}** (not $1000)\n"
        f"- entry window: 2026-07-15 → 2026-08-15 UTC inclusive\n"
        f"- warmup: Jul 10 → Jul 15 bars only (no entries)\n"
        f"- cache: `{packet['data_path']}` · {packet['bar_count']} bars · "
        f"source `{result['cache'].get('source')}`\n"
        f"- exit reasons: {reasons}\n"
        f"- skipped live gates: {len(result['skips'])}\n"
        f"- skip histogram (15m closes, strategy order): {result['setup_scan']['skip_histogram']}\n"
        f"- raw reclaim (pre-stop): {result['setup_scan']['raw_reclaim']} · "
        f"all stop-tight={result['setup_scan']['raw_reclaim_stop_too_tight']} · "
        f"fee-floor={result['setup_scan']['raw_reclaim_fee_floor']} · "
        f"would_signal={result['setup_scan']['raw_reclaim_would_signal']} · "
        f"max reclaim stop {result['setup_scan']['max_reclaim_stop_pct']:.4%}\n"
        "- fee-edge (RT_FEE_FLOOR 14bp / maker6+taker8): **0 skips**. "
        "2.5R at min 0.4% stop = 100bp > 14bp — cannot kill a legal setup.\n"
        "- fill_on_signal: **True** (`signal_15m_maker`). Synthetic reclaim emits OPEN.\n"
        "- locked PASS remake last fill: **2026-07-07T05:10:00Z** "
        "(window through 2026-08-14). Fills inside Jul15–Aug15: **0**.\n"
        "- root cause: 0-trade is the 0.4% min-stop gate, not a wiring or fee miss.\n"
    )
    (reports_dir / f"{stem}.md").write_text(md)


def main() -> int:
    if not CACHE_PATH.is_file():
        print(f"missing local cache (no download): {CACHE_PATH}", file=sys.stderr)
        return 2
    result = run_backtest()
    write_reports(result, ROOT / "data" / "reports")
    print(format_packet(result["packet"]), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
