"""Orchestrator wiring market data, strategy, risk, paper execution, learning, kill switch."""

from __future__ import annotations

from typing import Any, Optional

from crypto_perp_bot.config.settings import Settings, get_settings
from crypto_perp_bot.execution.mexc_stub import MexcClientStub
from crypto_perp_bot.execution.paper import PaperMatcher
from crypto_perp_bot.kill_switch.switch import KillSwitch
from crypto_perp_bot.learning_loop.loop import LearningLoop
from crypto_perp_bot.market_data.feed import PaperFeed, select_universe, passes_universe_gates
from crypto_perp_bot.metrics.report import expectancy, max_drawdown, win_rate
from crypto_perp_bot.metrics.sharpe import sharpe_stub
from crypto_perp_bot.models import IntentAction, Position, PositionLeg, Side
from crypto_perp_bot.persistence.store import Store
from crypto_perp_bot.risk_engine.engine import RiskEngine
from crypto_perp_bot.strategy_adapter.vwap_funding import VwapFundingStrategy

# 5m bars per calendar day
BARS_PER_DAY = 24 * 12  # 288


class PerpBot:
    def __init__(
        self,
        settings: Optional[Settings] = None,
        *,
        feed: Optional[PaperFeed] = None,
        seed: int = 42,
    ) -> None:
        self.settings = settings or get_settings()
        if self.settings.execution_mode != "paper":
            # Soft note: live placement still blocked in MexcClientStub
            pass
        self.store = Store(self.settings.resolved_db_path())
        self.feed = feed if feed is not None else PaperFeed(seed=seed)
        self.risk = RiskEngine(
            max_risk_pct=self.settings.max_risk_pct,
            hard_cap_leverage=self.settings.hard_cap_leverage,
            maker_fee=self.settings.maker_fee,
            taker_fee=self.settings.taker_fee,
            max_spread_bps=self.settings.max_spread_bps,
        )
        unlocked = self.store.get_float("unlocked_leverage", 3.0)
        self.risk.set_unlocked_leverage(unlocked)

        self.matcher = PaperMatcher(
            self.risk,
            maker_fee=self.settings.maker_fee,
            taker_fee=self.settings.taker_fee,
        )
        self.client = MexcClientStub(execution_mode=self.settings.execution_mode)
        self.kill = KillSwitch(
            daily_loss_kill_pct=self.settings.daily_loss_kill_pct,
            client=self.client,
        )
        if self.store.get_bool("halted"):
            self.kill.halted = True
            self.kill.halt_reason = self.store.get_meta("halt_reason") or "persisted halt"

        self.learning = LearningLoop(
            self.store,
            every_closes=self.settings.learn_every_closes,
            every_days=self.settings.learn_every_days,
        )
        # Default: Mr Market Setup A/B (vwap_funding_ab). Placeholder kept for smoke imports.
        self.strategy = VwapFundingStrategy(
            leverage=min(3.0, unlocked),
            taker_fee=self.settings.taker_fee,
        )
        # Reload persisted learning knobs onto the live strategy (restarts).
        self.learning.apply_to_strategy(self.strategy)

        eq = self.store.get_float("equity", self.settings.paper_equity)
        self.equity = eq
        self.day_start_equity = self.store.get_float("day_start_equity", eq)
        self._sim_bars_done = self.store.get_int("sim_bars_done", 0)
        self._open_entry_fees: dict[str, float] = {}
        # Restore open paper positions + strategy trail/_live so gate days stay honest
        self._reload_open_positions()

    def persist_runtime(self) -> None:
        self.store.set_meta("equity", str(self.equity))
        self.store.set_meta("day_start_equity", str(self.day_start_equity))
        self.store.set_meta("unlocked_leverage", str(self.risk.unlocked_leverage))
        self.store.set_meta("halted", "true" if self.kill.halted else "false")
        self.store.set_meta("halt_reason", self.kill.halt_reason)
        self.store.set_meta("sim_bars_done", str(self._sim_bars_done))
        self.learning.save()
        self._persist_open_positions()

    @staticmethod
    def _serialize_live(live: dict[str, Any]) -> dict[str, Any]:
        """JSON-safe copy of strategy `_live` trail meta (never widen across restart)."""
        out: dict[str, Any] = {}
        for k, v in (live or {}).items():
            if k == "side":
                out[k] = v.value if isinstance(v, Side) else str(v)
            elif isinstance(v, (str, int, float, bool)) or v is None:
                out[k] = v
            elif isinstance(v, dict):
                nested: dict[str, Any] = {}
                for sk, sv in v.items():
                    if isinstance(sv, (str, int, float, bool)) or sv is None:
                        nested[sk] = sv
                    else:
                        try:
                            nested[sk] = float(sv)
                        except (TypeError, ValueError):
                            nested[sk] = str(sv)
                out[k] = nested
            else:
                try:
                    out[k] = float(v)
                except (TypeError, ValueError):
                    out[k] = str(v)
        return out

    def _position_to_row(self, symbol: str, pos: Position) -> dict[str, Any]:
        legs = [
            {
                "entry_price": float(leg.entry_price),
                "size": float(leg.size),
                "stop_price": float(leg.stop_price),
                "opened_at": leg.opened_at.isoformat() if leg.opened_at else None,
            }
            for leg in pos.legs
        ]
        live_raw = getattr(self.strategy, "_live", {}).get(symbol) or {}
        return {
            "symbol": symbol,
            "side": pos.side.value,
            "leverage": float(pos.leverage),
            "trail_stop": None if pos.trail_stop is None else float(pos.trail_stop),
            "profit_locked": bool(pos.profit_locked),
            "add_count": int(pos.add_count),
            "position_id": pos.position_id,
            "opened_at": pos.opened_at.isoformat() if pos.opened_at else None,
            "legs": legs,
            "entry_fee": float(self._open_entry_fees.get(symbol, 0.0)),
            "live": self._serialize_live(live_raw),
        }

    def _persist_open_positions(self) -> None:
        rows = [
            self._position_to_row(sym, pos)
            for sym, pos in self.matcher.positions.items()
        ]
        self.store.replace_open_positions(rows)

    def _reload_open_positions(self) -> None:
        """Load SQLite open positions into PaperMatcher + strategy `_live` trail state."""
        from datetime import datetime

        rows = self.store.list_open_positions()
        self.matcher.positions.clear()
        self._open_entry_fees.clear()
        live_map = getattr(self.strategy, "_live", None)
        if live_map is None:
            self.strategy._live = {}
            live_map = self.strategy._live
        else:
            live_map.clear()

        for row in rows:
            legs: list[PositionLeg] = []
            for leg in row.get("legs") or []:
                opened = leg.get("opened_at")
                opened_dt = None
                if isinstance(opened, str) and opened:
                    try:
                        opened_dt = datetime.fromisoformat(opened)
                    except ValueError:
                        opened_dt = None
                kwargs: dict[str, Any] = {
                    "entry_price": float(leg["entry_price"]),
                    "size": float(leg["size"]),
                    "stop_price": float(leg["stop_price"]),
                }
                if opened_dt is not None:
                    kwargs["opened_at"] = opened_dt
                legs.append(PositionLeg(**kwargs))
            if not legs:
                continue
            side = Side(row["side"])
            pos_kwargs: dict[str, Any] = {
                "symbol": row["symbol"],
                "side": side,
                "leverage": float(row["leverage"]),
                "legs": legs,
                "trail_stop": row.get("trail_stop"),
                "profit_locked": bool(row.get("profit_locked")),
                "add_count": int(row.get("add_count") or 0),
            }
            if row.get("position_id"):
                pos_kwargs["position_id"] = row["position_id"]
            opened_at = row.get("opened_at")
            if isinstance(opened_at, str) and opened_at:
                try:
                    pos_kwargs["opened_at"] = datetime.fromisoformat(opened_at)
                except ValueError:
                    pass
            pos = Position(**pos_kwargs)
            # Ensure trail_stop is set so effective_stop never falls back wider
            if pos.trail_stop is None:
                pos.trail_stop = float(
                    (row.get("live") or {}).get("effective_stop")
                    or pos.effective_stop
                )
            self.matcher.positions[row["symbol"]] = pos
            fee = float(row.get("entry_fee") or 0.0)
            if fee:
                self._open_entry_fees[row["symbol"]] = fee
            live = dict(row.get("live") or {})
            if "side" in live:
                try:
                    live["side"] = Side(str(live["side"]))
                except ValueError:
                    live["side"] = side
            else:
                live["side"] = side
            # Keep matcher trail and strategy effective_stop aligned (tighter wins)
            if live.get("effective_stop") is None and pos.trail_stop is not None:
                live["effective_stop"] = float(pos.trail_stop)
            elif pos.trail_stop is not None and live.get("effective_stop") is not None:
                eff = float(live["effective_stop"])
                ts = float(pos.trail_stop)
                if side == Side.LONG:
                    tight = max(eff, ts)
                else:
                    tight = min(eff, ts)
                live["effective_stop"] = tight
                pos.trail_stop = tight
            live_map[row["symbol"]] = live

    def _open_positions_summary(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for sym, pos in self.matcher.positions.items():
            book = self.feed.snapshot(sym)
            mark = book.mid
            if pos.side == Side.LONG:
                upnl = (mark - pos.avg_entry) * pos.total_size
            else:
                upnl = (pos.avg_entry - mark) * pos.total_size
            rows.append(
                {
                    "symbol": sym,
                    "side": pos.side.value,
                    "entry": round(pos.avg_entry, 6),
                    "size": round(pos.total_size, 8),
                    "leverage": pos.leverage,
                    "stop": round(pos.effective_stop, 6),
                    "mark": round(mark, 6),
                    "upnl": round(upnl, 4),
                    "add_count": pos.add_count,
                    "profit_locked": pos.profit_locked,
                }
            )
        return rows

    def _sharpe_status(self) -> dict[str, Any]:
        pnls = self.store.list_closed_pnls_chrono()
        initial = self.settings.paper_equity
        value, reason = sharpe_stub(pnls, initial_equity=initial)
        return {
            "value": None if value is None else round(float(value), 4),
            "n_a": value is None,
            "reason": reason,
            "n_trades": len(pnls),
            "paper_gate_threshold": 1.0,
            "note": (
                "display stub only — paper-gate Sharpe≥1 is a separate ops checklist, "
                "not auto-passed here"
            ),
        }

    def status(self) -> dict[str, Any]:
        universe = select_universe(
            self.feed,
            closed_trade_count=self.store.closed_trade_count(),
            max_spread_bps=self.settings.max_spread_bps,
            min_depth_usd=self.settings.min_depth_usd_10bps,
        )
        opens = self._open_positions_summary()
        sharpe = self._sharpe_status()
        pnls = self.store.list_closed_pnls_chrono()
        exp_val, exp_reason = expectancy(pnls)
        wr_val, wr_reason = win_rate(pnls)
        # Reconstruct equity curve from closed PnLs for lifetime DD display
        eq_curve = [float(self.settings.paper_equity)]
        for p in pnls:
            eq_curve.append(eq_curve[-1] + float(p))
        # Prefer live equity as tip if it differs (open fees / unrealized path)
        if abs(eq_curve[-1] - self.equity) > 1e-6:
            eq_curve.append(float(self.equity))
        dd_abs, dd_pct, dd_reason = max_drawdown(eq_curve)
        return {
            "execution_mode": self.settings.execution_mode,
            "equity": self.equity,
            "day_start_equity": self.day_start_equity,
            "halted": self.kill.halted,
            "halt_reason": self.kill.halt_reason,
            "unlocked_leverage": self.risk.unlocked_leverage,
            "hard_cap_leverage": self.settings.hard_cap_leverage,
            "max_risk_pct": self.settings.max_risk_pct,
            "fees": {
                "maker": self.settings.maker_fee,
                "taker": self.settings.taker_fee,
            },
            "closed_trades": self.store.closed_trade_count(),
            "open_positions": opens,
            "open_position_count": len(opens),
            "sharpe_stub": sharpe,
            "expectancy_after_fees": {
                "value": None if exp_val is None else round(float(exp_val), 4),
                "n_a": exp_val is None,
                "reason": exp_reason,
                "n_trades": len(pnls),
            },
            "win_rate": {
                "value": None if wr_val is None else round(float(wr_val), 4),
                "n_a": wr_val is None,
                "reason": wr_reason,
                "n_trades": len(pnls),
            },
            "max_drawdown": {
                "dollars": None if dd_abs is None else round(float(dd_abs), 4),
                "pct": None if dd_pct is None else round(float(dd_pct), 6),
                "n_a": dd_abs is None,
                "reason": dd_reason,
                "note": "from closed-trade equity reconstruction (+ live tip)",
            },
            "sim_bars_done": self._sim_bars_done,
            "universe": universe,
            "strategy": self.strategy.name,
            "learning": self.learning.state.to_dict(),
            "paper_gate": {
                "sharpe_target": 1.0,
                "dd_limit_enforced": True,
                "fee_stress_2x": True,
                "kill_switch": True,
                "live_orders": False,
            },
        }

    def scan(self) -> list[dict[str, Any]]:
        universe = select_universe(
            self.feed,
            closed_trade_count=self.store.closed_trade_count(),
            max_spread_bps=self.settings.max_spread_bps,
            min_depth_usd=self.settings.min_depth_usd_10bps,
        )
        rows: list[dict[str, Any]] = []
        # Also show top20 gate status for visibility
        from crypto_perp_bot.market_data.feed import TOP20_USDTM

        for sym in TOP20_USDTM:
            book = self.feed.snapshot(sym)
            ok, reason = passes_universe_gates(
                book,
                self.settings.max_spread_bps,
                self.settings.min_depth_usd_10bps,
            )
            rows.append(
                {
                    "symbol": sym,
                    "in_active_universe": sym in universe,
                    "mid": round(book.mid, 4),
                    "spread_bps": round(book.spread_bps, 3),
                    "depth_10bps_usd": round(book.min_depth_10bps_usd, 2),
                    "volume_24h_usd": round(book.volume_24h_usd, 2),
                    "funding_rate": book.funding_rate,
                    "gate_ok": ok,
                    "gate_reason": reason,
                }
            )
        return rows

    def smoke_scan_intents(self) -> list[dict[str, Any]]:
        """Run vwap_funding_ab on active universe; validate via risk (no force open)."""
        if self.kill.halted:
            return [{"error": "halted", "reason": self.kill.halt_reason}]
        universe = select_universe(
            self.feed,
            closed_trade_count=self.store.closed_trade_count(),
            max_spread_bps=self.settings.max_spread_bps,
            min_depth_usd=self.settings.min_depth_usd_10bps,
        )
        out: list[dict[str, Any]] = []
        for sym in universe:
            ctx = self.feed.bar_context(sym)
            pos = self.matcher.positions.get(sym)
            intents = self.strategy.on_bar(
                sym,
                ctx["candles_5m"],
                ctx["book"],
                open_interest=ctx["open_interest"],
                oi_prev=ctx["oi_prev"],
                oi_change_pct=ctx["oi_change_pct"],
                candles_15m=ctx["candles_15m"],
                candles_1d=ctx["candles_1d"],
                price_change_1h=ctx["price_change_1h"],
                position=pos,
                unlocked_leverage=self.risk.unlocked_leverage,
            )
            for intent in intents:
                dec = self.risk.validate_open(
                    intent, self.equity, book=ctx["book"], halted=self.kill.halted
                )
                out.append(
                    {
                        "symbol": sym,
                        "side": intent.side.value,
                        "approved": dec.approved,
                        "reason": dec.reason,
                        "leverage": dec.adjusted_leverage,
                        "size_usd": intent.size_usd,
                        "edge_bps": intent.expected_edge_bps,
                    }
                )
        self.kill.check_daily_loss(self.equity, self.day_start_equity)
        self.persist_runtime()
        return out

    def _funding_for_bar(self, bar_index: int) -> float:
        """Deterministic mild funding oscillation so Setup B can fire in long sims."""
        # ~8h funding epochs → 96 five-minute bars
        phase = (bar_index % 96) / 96.0
        # Range roughly [-0.0012, +0.0012]
        import math

        return 0.0012 * math.sin(2.0 * math.pi * phase)

    def _sync_trail_from_strategy(self, symbol: str) -> None:
        """Apply never-widen trail from strategy live meta onto the paper position."""
        pos = self.matcher.positions.get(symbol)
        if pos is None:
            return
        live = getattr(self.strategy, "_live", {}).get(symbol) or {}
        proposed = live.get("effective_stop")
        if proposed is None:
            return
        dec = self.risk.validate_stop_update(pos, float(proposed))
        if not dec.approved:
            return
        pos.trail_stop = float(proposed)
        # +1R BE+fees path → treat as profit banked for hybrid-add eligibility
        entry = float(live.get("entry", pos.avg_entry))
        stop_distance = float(live.get("stop_distance") or 0.0)
        if stop_distance > 0 and entry > 0:
            book_mid = self.feed.mid(symbol)
            if pos.side == Side.LONG:
                r_now = (book_mid - entry) / stop_distance
            else:
                r_now = (entry - book_mid) / stop_distance
            if r_now >= 1.0:
                pos.profit_locked = True

    def _realize_close(self, symbol: str, book, meta: Optional[dict] = None) -> Optional[dict]:
        pos = self.matcher.positions.get(symbol)
        if pos is None:
            return None
        entry = pos.avg_entry
        size = pos.total_size
        side = pos.side
        lev = pos.leverage
        entry_fee = self._open_entry_fees.pop(symbol, 0.0)
        fill = self.matcher.close_position(symbol, book)
        if fill is None:
            return None
        if side == Side.LONG:
            gross = (fill.price - entry) * size
        else:
            gross = (entry - fill.price) * size
        fees = entry_fee + fill.fee
        pnl = gross - fill.fee  # entry fee already removed from equity at open
        # Net equity impact at close is gross - exit fee (entry fee already deducted)
        self.equity += gross - fill.fee
        trade = {
            "symbol": symbol,
            "side": side.value,
            "entry": entry,
            "exit": fill.price,
            "size": size,
            "pnl": pnl,  # after fees (entry+exit reflected vs equity path)
            "fees": fees,
            "leverage": lev,
            "meta": meta or {},
        }
        # Store net-of-all-fees PnL for Sharpe (subtract entry fee from recorded pnl)
        trade["pnl"] = gross - fees
        self.store.record_closed_trade(trade)
        if symbol in getattr(self.strategy, "_live", {}):
            self.strategy._live.pop(symbol, None)
        return trade

    def _execute_intents(self, symbol: str, intents, book) -> dict[str, int]:
        stats = {"opened": 0, "closed": 0, "added": 0, "rejected": 0}
        for intent in intents:
            if intent.action == IntentAction.OPEN:
                if symbol in self.matcher.positions:
                    stats["rejected"] += 1
                    continue
                ok, _reason, _pos, fill = self.matcher.try_open(
                    intent, self.equity, book=book, halted=self.kill.halted
                )
                if ok and fill is not None:
                    self.equity -= fill.fee
                    self._open_entry_fees[symbol] = fill.fee
                    stats["opened"] += 1
                else:
                    stats["rejected"] += 1
            elif intent.action == IntentAction.CLOSE:
                trade = self._realize_close(symbol, book, meta=intent.meta)
                if trade:
                    stats["closed"] += 1
                else:
                    stats["rejected"] += 1
            elif intent.action == IntentAction.ADD:
                pos = self.matcher.positions.get(symbol)
                if pos is None:
                    stats["rejected"] += 1
                    continue
                tighter = pos.effective_stop
                ok, _reason, _pos, fill = self.matcher.try_add(
                    intent,
                    self.equity,
                    book,
                    funding_adverse=False,
                    profit_banked=pos.profit_locked,
                    tighter_trail=tighter,
                )
                if ok and fill is not None:
                    self.equity -= fill.fee
                    self._open_entry_fees[symbol] = (
                        self._open_entry_fees.get(symbol, 0.0) + fill.fee
                    )
                    stats["added"] += 1
                else:
                    stats["rejected"] += 1
            else:
                stats["rejected"] += 1
        return stats

    def process_bar(self, *, bar_index: int = 0) -> dict[str, Any]:
        """One 5m bar: advance feed, run strategy+risk+paper matcher for universe."""
        if self.kill.halted:
            return {"halted": True, "reason": self.kill.halt_reason}

        self.feed.advance(1)
        funding = self._funding_for_bar(bar_index)
        universe = select_universe(
            self.feed,
            closed_trade_count=self.store.closed_trade_count(),
            max_spread_bps=self.settings.max_spread_bps,
            min_depth_usd=self.settings.min_depth_usd_10bps,
        )
        # Always manage open symbols even if temporarily outside universe
        symbols = list(dict.fromkeys(list(universe) + list(self.matcher.positions.keys())))

        tallies = {"opened": 0, "closed": 0, "added": 0, "rejected": 0}
        for sym in symbols:
            ctx = self.feed.bar_context(sym, funding_rate=funding)
            pos = self.matcher.positions.get(sym)
            intents = self.strategy.on_bar(
                sym,
                ctx["candles_5m"],
                ctx["book"],
                open_interest=ctx["open_interest"],
                oi_prev=ctx["oi_prev"],
                oi_change_pct=ctx["oi_change_pct"],
                candles_15m=ctx["candles_15m"],
                candles_1d=ctx["candles_1d"],
                price_change_1h=ctx["price_change_1h"],
                position=pos,
                unlocked_leverage=self.risk.unlocked_leverage,
            )
            # Sync trail before executing closes (manage_open already updated live meta)
            if pos is not None:
                self._sync_trail_from_strategy(sym)
            s = self._execute_intents(sym, intents, ctx["book"])
            for k, v in s.items():
                tallies[k] += v

        # Daily loss circuit (paper)
        if self.kill.check_daily_loss(self.equity, self.day_start_equity):
            books = {
                sym: self.feed.snapshot(sym) for sym in list(self.matcher.positions.keys())
            }
            for sym in list(self.matcher.positions.keys()):
                self._realize_close(sym, books.get(sym), meta={"reason": "daily_kill"})
            self.kill.execute(lambda _b: [], {}, self.kill.halt_reason or "daily loss")

        # Learning may fire when 30 closes hit during sim
        learn = self.learning.review_if_due(
            self.store.closed_trade_count(),
            strategy=self.strategy,
        )

        # Roll day_start every BARS_PER_DAY sim bars
        self._sim_bars_done += 1
        if self._sim_bars_done % BARS_PER_DAY == 0:
            self.day_start_equity = self.equity

        self.persist_runtime()
        return {
            "bar_index": bar_index,
            "funding": funding,
            "universe": universe,
            "equity": self.equity,
            "closed_trades": self.store.closed_trade_count(),
            "open_positions": list(self.matcher.positions.keys()),
            "tallies": tallies,
            "learning": learn,
            "halted": self.kill.halted,
        }

    def run_paper(
        self,
        *,
        bars: Optional[int] = None,
        days: Optional[float] = None,
        seed: Optional[int] = None,
        warmup: int = 60,
        flatten_at_end: bool = True,
    ) -> dict[str, Any]:
        """Same as run_paper but with accurate bars_run counter."""
        if bars is None and days is None:
            days = 1.0
        if bars is None:
            bars = int(round(float(days) * BARS_PER_DAY))
        if bars < 1:
            raise ValueError("bars must be >= 1")

        if seed is not None:
            self.feed = PaperFeed(seed=seed)

        eq_start = self.equity
        closed_start = self.store.closed_trade_count()
        self.feed.ensure_history_all(n=max(warmup, 60))

        bars_run = 0
        learning_events = 0
        equity_curve: list[float] = [float(eq_start)]
        for i in range(bars):
            if self.kill.halted:
                break
            rec = self.process_bar(bar_index=i)
            bars_run += 1
            equity_curve.append(float(self.equity))
            if rec.get("learning"):
                learning_events += 1

        flattened = 0
        if flatten_at_end and self.matcher.positions:
            books = {
                sym: self.feed.snapshot(sym) for sym in list(self.matcher.positions.keys())
            }
            for sym in list(self.matcher.positions.keys()):
                t = self._realize_close(
                    sym, books.get(sym), meta={"reason": "sim_end_flatten"}
                )
                if t:
                    flattened += 1
            self.persist_runtime()
            equity_curve.append(float(self.equity))

        all_pnls = self.store.list_closed_pnls_chrono()
        run_pnls = all_pnls[closed_start:]
        sharpe_val, sharpe_reason = sharpe_stub(
            all_pnls, initial_equity=self.settings.paper_equity
        )
        # Run-scoped Sharpe from this run's closed trades only (after fees)
        run_sharpe_val, run_sharpe_reason = sharpe_stub(
            run_pnls, initial_equity=eq_start
        )
        dd_abs, dd_pct, dd_reason = max_drawdown(equity_curve)
        exp_val, exp_reason = expectancy(run_pnls)
        wr_val, wr_reason = win_rate(run_pnls)
        closed_delta = self.store.closed_trade_count() - closed_start
        return {
            "bars_requested": bars,
            "bars_run": bars_run,
            "days_equiv": round(bars / BARS_PER_DAY, 4),
            "seed": seed if seed is not None else getattr(self.feed, "seed", None),
            "equity_start": round(eq_start, 4),
            "equity_end": round(self.equity, 4),
            "pnl_total": round(self.equity - eq_start, 4),
            "closed_trades": closed_delta,
            "closed_trades_start": closed_start,
            "closed_trades_end": self.store.closed_trade_count(),
            "closed_trades_delta": closed_delta,
            "win_rate": None if wr_val is None else round(float(wr_val), 4),
            "win_rate_detail": {
                "value": None if wr_val is None else round(float(wr_val), 4),
                "n_a": wr_val is None,
                "reason": wr_reason,
                "n_trades": len(run_pnls),
            },
            "expectancy_after_fees": None
            if exp_val is None
            else round(float(exp_val), 4),
            "expectancy_detail": {
                "value": None if exp_val is None else round(float(exp_val), 4),
                "n_a": exp_val is None,
                "reason": exp_reason,
                "n_trades": len(run_pnls),
                "note": "mean PnL per closed trade during this run (after fees)",
            },
            "max_drawdown_dollars": None if dd_abs is None else round(float(dd_abs), 4),
            "max_drawdown_pct": None if dd_pct is None else round(float(dd_pct), 6),
            "max_drawdown": {
                "dollars": None if dd_abs is None else round(float(dd_abs), 4),
                "pct": None if dd_pct is None else round(float(dd_pct), 6),
                "n_a": dd_abs is None,
                "reason": dd_reason,
                "equity_points": len(equity_curve),
                "note": "peak-to-trough from per-bar equity curve during this run",
            },
            "flattened_at_end": flattened,
            "open_positions": self._open_positions_summary(),
            "learning_events": learning_events,
            "halted": self.kill.halted,
            "halt_reason": self.kill.halt_reason,
            "sharpe_stub": {
                "value": None if sharpe_val is None else round(float(sharpe_val), 4),
                "reason": sharpe_reason,
                "n_a": sharpe_val is None,
                "paper_gate_threshold": 1.0,
                "note": "stub display only; ≥1 is ops checklist not auto-gated here",
                "scope": "all_closed_trades",
            },
            "sharpe_stub_run": {
                "value": None if run_sharpe_val is None else round(float(run_sharpe_val), 4),
                "reason": run_sharpe_reason,
                "n_a": run_sharpe_val is None,
                "paper_gate_threshold": 1.0,
                "note": "after-fees stub from this run's closed trades only",
                "scope": "this_run",
            },
            "execution_mode": self.settings.execution_mode,
            "live_orders": False,
            "feed_note": (
                "random-walk paper feed — not a real edge backtest; "
                "numbers are for readability / plumbing only"
            ),
        }

    # Public alias used by CLI
    def trigger_kill(self, reason: str = "manual") -> dict[str, Any]:
        books = {
            sym: self.feed.snapshot(sym) for sym in list(self.matcher.positions.keys())
        }
        # Realize PnL on flatten for paper equity integrity
        for sym in list(self.matcher.positions.keys()):
            self._realize_close(sym, books.get(sym), meta={"reason": "kill"})
        result = self.kill.execute(lambda _b: [], {}, reason)
        self.persist_runtime()
        return result

    def review_learning(
        self, suggested: tuple[str, float] | None = None
    ) -> dict[str, Any] | None:
        """One-variable review when due; apply accepted knob to live VwapFundingStrategy."""
        result = self.learning.review_if_due(
            self.store.closed_trade_count(),
            suggested=suggested,
            strategy=self.strategy,
        )
        self.persist_runtime()
        return result
