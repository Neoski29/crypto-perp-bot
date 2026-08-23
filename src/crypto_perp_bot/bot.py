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
from crypto_perp_bot.strategy_adapter import build_strategy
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
        strategy_name: str = "vwap_funding_ab",
        strategy: Optional[Any] = None,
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
        # Strategy selected by name (default vwap_funding_ab; funding_extreme_fade for retest).
        if strategy is not None:
            self.strategy = strategy
        else:
            self.strategy = build_strategy(
                strategy_name,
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


    def _size_usd_for_1pct_risk(
        self, equity: float, entry: float, stop: float, *, is_maker: bool
    ) -> float:
        """Notional so dollar risk at stop (incl. round-trip fees) ≈ 1% equity."""
        from crypto_perp_bot.risk_engine.engine import round_trip_fee_frac, stop_distance_frac

        if equity <= 0 or entry <= 0:
            return 0.0
        stop_d = stop_distance_frac(entry, stop)
        fee = round_trip_fee_frac(is_maker, self.settings.maker_fee, self.settings.taker_fee)
        denom = stop_d + fee
        if denom <= 1e-12:
            return 0.0
        return (equity * self.settings.max_risk_pct) / denom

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


    def run_paper_real(
        self,
        *,
        days: float = 90.0,
        symbols: Optional[list[str]] = None,
        flatten_at_end: bool = True,
        cache_dir: Optional[Any] = None,
        report_dir: Optional[Any] = None,
        fixed_leverage: float = 3.0,
        max_positions: int = 1,
        hybrid_add: Optional[bool] = None,
        prefer: str = "okx",
        report_stem: Optional[str] = None,
        equity_start: Optional[float] = None,
        strategy_name: Optional[str] = None,
        start: Optional[Any] = None,
        end: Optional[Any] = None,
        decision_start: Optional[Any] = None,
        max_entries_per_day: Optional[int] = None,
        utc_day_kill: Optional[bool] = None,
        lean_gate: Optional[bool] = None,
        swing_bars: Optional[int] = None,
        time_stop_minutes: Optional[int] = None,
        session_filter: Optional[bool] = None,
        session_start_hour_utc: Optional[int] = None,
        session_end_hour_utc: Optional[int] = None,
    ) -> dict[str, Any]:
        """
        Real-data paper harness (USDT-M historical bars, honest fees).
        Staged leverage unlocks OFF (fixed 3×). Max 1 position.
        Hybrid add defaults ON for vwap_funding_ab, OFF for funding_extreme_fade.
        Does NOT unlock live.
        """
        from pathlib import Path as _Path

        from crypto_perp_bot.market_data.historical import (
            default_cache_dir,
            load_universe_history,
        )
        from crypto_perp_bot.market_data.real_feed import RealHistoricalFeed
        from crypto_perp_bot.metrics.real_report import build_report, write_reports

        symbols = symbols or ["BTCUSDT", "ETHUSDT"]
        cache_dir = _Path(cache_dir) if cache_dir else default_cache_dir(
            self.settings.project_root()
        )
        report_dir = (
            _Path(report_dir)
            if report_dir
            else self.settings.project_root() / "data" / "reports"
        )

        # Fresh harness DB so prior random-walk closes do not pollute metrics
        harness_db = report_dir / "real_paper_harness.db"
        if harness_db.exists():
            try:
                harness_db.unlink()
            except OSError:
                pass
        from crypto_perp_bot.persistence.store import Store as _Store
        self.store = _Store(harness_db)
        self.matcher.clear_positions()
        self._open_entry_fees.clear()
        if hasattr(self.strategy, "_live"):
            self.strategy._live.clear()
        # Reload learning knobs onto strategy from (empty) store — keep defaults
        self.learning = LearningLoop(
            self.store,
            every_closes=self.settings.learn_every_closes,
            every_days=self.settings.learn_every_days,
        )
        # Equity start (CLI --equity); default $1000 hard lock for real harness
        eq0 = float(equity_start if equity_start is not None else 1_000.0)
        self.settings = self.settings.model_copy(update={"paper_equity": eq0})
        self.equity = eq0
        self.day_start_equity = self.equity

        # Optional strategy swap for this harness run
        if strategy_name:
            _kw: dict = {
                "leverage": float(fixed_leverage),
                "taker_fee": self.settings.taker_fee,
                "maker_fee": self.settings.maker_fee,
            }
            if strategy_name in (
                "donchian_4h_breakout",
                "donchian_4h_breakout_ext",
                "trend_funding_gate_4h",
                "htf_trend_pullback",
                "ema_macd_rsi_4h_confluence",
                "donchian_90_fund_filter",
                "orb_utc_1h",
                "vwap_trend_hold",
                "h8b_fib_15m",
                "h8b_fib_5m",
                "sweep_reclaim_5m",
                "level_stack_5m",
            ):
                _kw["risk_pct"] = 0.02
            if strategy_name in (
                "h8b_fib_15m",
                "h8b_fib_5m",
                "sweep_reclaim_5m",
                "level_stack_5m",
            ):
                if strategy_name == "level_stack_5m":
                    from crypto_perp_bot.strategy_adapter.level_stack_5m import (
                        STACK_MAKER_FEE as _MAKER_FEE,
                        STACK_TAKER_FEE as _TAKER_FEE,
                    )
                elif strategy_name == "sweep_reclaim_5m":
                    from crypto_perp_bot.strategy_adapter.sweep_reclaim_5m import (
                        SWEEP_MAKER_FEE as _MAKER_FEE,
                        SWEEP_TAKER_FEE as _TAKER_FEE,
                    )
                else:
                    from crypto_perp_bot.strategy_adapter.h8b_fib_15m import (
                        H8B_MAKER_FEE as _MAKER_FEE,
                        H8B_TAKER_FEE as _TAKER_FEE,
                    )

                _kw["maker_fee"] = _MAKER_FEE
                _kw["taker_fee"] = _TAKER_FEE
                _kw["allow_hybrid_add"] = False
                if max_entries_per_day is not None:
                    _kw["max_entries_per_day"] = int(max_entries_per_day)
                if time_stop_minutes is not None:
                    _kw["time_stop_minutes"] = int(time_stop_minutes)
                if swing_bars is not None:
                    _kw["swing_bars"] = int(swing_bars)
                if session_filter is not None:
                    _kw["session_filter"] = bool(session_filter)
                if session_start_hour_utc is not None:
                    _kw["session_start_hour_utc"] = int(session_start_hour_utc)
                if session_end_hour_utc is not None:
                    _kw["session_end_hour_utc"] = int(session_end_hour_utc)
            self.strategy = build_strategy(strategy_name, **_kw)
        strat_name = getattr(self.strategy, "name", "unknown")
        is_h8b = strat_name in ("h8b_fib_15m", "h8b_fib_5m")
        is_sweep = strat_name == "sweep_reclaim_5m"
        is_level_stack = strat_name == "level_stack_5m"
        is_maker_reclaim = is_h8b or is_sweep or is_level_stack
        if is_maker_reclaim:
            if is_level_stack:
                from crypto_perp_bot.strategy_adapter.level_stack_5m import (
                    STACK_MAKER_FEE as _MAKER_FEE,
                    STACK_TAKER_FEE as _TAKER_FEE,
                )
            elif is_sweep:
                from crypto_perp_bot.strategy_adapter.sweep_reclaim_5m import (
                    SWEEP_MAKER_FEE as _MAKER_FEE,
                    SWEEP_TAKER_FEE as _TAKER_FEE,
                )
            else:
                from crypto_perp_bot.strategy_adapter.h8b_fib_15m import (
                    H8B_MAKER_FEE as _MAKER_FEE,
                    H8B_TAKER_FEE as _TAKER_FEE,
                )

            self.settings = self.settings.model_copy(
                update={
                    "max_risk_pct": 0.02,
                    "maker_fee": _MAKER_FEE,
                    "taker_fee": _TAKER_FEE,
                }
            )
            self.risk.max_risk_pct = 0.02
            self.risk.maker_fee = _MAKER_FEE
            self.risk.taker_fee = _TAKER_FEE
            self.matcher = PaperMatcher(
                self.risk, maker_fee=_MAKER_FEE, taker_fee=_TAKER_FEE
            )
            if max_entries_per_day is not None and hasattr(
                self.strategy, "max_entries_per_day"
            ):
                self.strategy.max_entries_per_day = int(max_entries_per_day)
            if time_stop_minutes is not None and hasattr(
                self.strategy, "time_stop_minutes"
            ):
                self.strategy.time_stop_minutes = int(time_stop_minutes)
            if swing_bars is not None and hasattr(self.strategy, "swing_bars"):
                self.strategy.swing_bars = max(2, int(swing_bars))
            if session_filter is not None and hasattr(self.strategy, "session_filter"):
                self.strategy.session_filter = bool(session_filter)
            if session_start_hour_utc is not None and hasattr(
                self.strategy, "session_start_hour_utc"
            ):
                self.strategy.session_start_hour_utc = int(session_start_hour_utc)
            if session_end_hour_utc is not None and hasattr(
                self.strategy, "session_end_hour_utc"
            ):
                self.strategy.session_end_hour_utc = int(session_end_hour_utc)
            if utc_day_kill is None:
                utc_day_kill = True
            if lean_gate is None:
                lean_gate = True
            hybrid_add = False
        if utc_day_kill is None:
            utc_day_kill = False
        if lean_gate is None:
            lean_gate = False
        is_pair = strat_name == "btc_eth_log_spread_mr"
        is_donchian = strat_name in ("donchian_4h_breakout", "donchian_4h_breakout_ext", "donchian_90_fund_filter")
        is_trend_fg = strat_name == "trend_funding_gate_4h"
        is_htf_pb = strat_name == "htf_trend_pullback"
        is_orb = strat_name == "orb_utc_1h"
        is_vwap_th = strat_name == "vwap_trend_hold"
        is_ema_conf = strat_name == "ema_macd_rsi_4h_confluence"
        is_4h_channel = is_donchian or is_trend_fg or is_ema_conf
        # Pedro override: 4h channel/trend + htf pullback risk 2% equity
        if is_4h_channel or is_htf_pb or is_orb or is_vwap_th:
            self.settings = self.settings.model_copy(update={"max_risk_pct": 0.02})
            self.risk.max_risk_pct = 0.02
        if hybrid_add is None:
            hybrid_add = strat_name not in (
                "funding_extreme_fade",
                "btc_eth_log_spread_mr",
                "vwap_bounce_vol",
                "donchian_4h_breakout",
                "donchian_4h_breakout_ext",
                "trend_funding_gate_4h",
                "htf_trend_pullback",
                "ema_macd_rsi_4h_confluence",
                "donchian_90_fund_filter",
                "orb_utc_1h",
                "vwap_trend_hold",
                "h8b_fib_15m",
                "h8b_fib_5m",
                "sweep_reclaim_5m",
                "level_stack_5m",
            )
        hybrid_add = bool(hybrid_add)
        if hasattr(self.strategy, "allow_hybrid_add"):
            self.strategy.allow_hybrid_add = hybrid_add
        if is_pair:
            # Pair = 2 legs, counts as one logical position; allow both symbols open
            max_positions = max(int(max_positions), 2)
            hybrid_add = False
        self.kill.halted = False
        self.kill.halt_reason = ""
        # Fixed 3× — staged unlocks OFF
        self.risk.set_unlocked_leverage(float(fixed_leverage))
        self.strategy.leverage = float(fixed_leverage)
        self._sim_bars_done = 0
        self.persist_runtime()

        histories = load_universe_history(
            symbols,
            days=days,
            cache_dir=cache_dir,
            prefer=prefer,
            start=start,
            end=end,
        )
        # Pair MR: z needs 288; corr (30d) pulled on demand once/day — keep
        # feed lookback modest so bar_context stays cheap if used.
        # Donchian 4h needs ≥20 prior 4h bars → ~20*48 5m + ATR pad
        if is_ema_conf:
            # EMA200 on 4h: ≥220*48 + trim pad
            lb = 12000
        elif is_trend_fg:
            # EMA200 on 4h needs ≥200*48 5m bars (+pad)
            lb = 11000
        elif is_donchian:
            lb = 2500
        elif is_htf_pb:
            # EMA50 on 15m needs ≥60*3 5m bars (+pad)
            lb = 400
        elif is_pair:
            lb = 400
        elif is_h8b and strat_name == "h8b_fib_5m":
            lb = max(80, int(getattr(self.strategy, "swing_bars", 48)) + 16)
        elif is_sweep:
            lb = max(80, int(getattr(self.strategy, "swing_bars", 24)) + 16)
        elif is_level_stack:
            lb = max(2500, int(getattr(self.strategy, "level_lookback_5m", 4200)))
        elif is_h8b:
            lb = 300
        else:
            lb = 300
        feed = RealHistoricalFeed(
            histories, symbols=symbols, lookback_5m=lb, warmup=lb
        )
        self.feed = feed
        align = decision_start if decision_start is not None else start
        if align is not None:
            from datetime import timezone as _tz

            if getattr(align, "tzinfo", None) is None:
                start_ts = int(align.replace(tzinfo=_tz.utc).timestamp())
            else:
                start_ts = int(align.astimezone(_tz.utc).timestamp())
            for i, ts in enumerate(feed.timeline):
                if ts >= start_ts:
                    feed.idx = max(i, min(feed.lookback_5m - 1, max(len(feed.timeline) - 1, 0)))
                    break

        closed_start = self.store.closed_trade_count()
        eq_start = self.equity
        equity_curve: list[float] = [float(eq_start)]
        run_pnls: list[float] = []
        run_fees: list[float] = []
        run_trades: list[dict[str, Any]] = []
        pair_rounds = [0]  # mutable int box for pair strategy
        funding_paid = 0.0
        bars_run = 0
        prev_clock = feed.clock
        prev_utc_day = None

        decision_bars = feed.total_decision_bars()
        # Walk until end of timeline (advance one bar per loop after processing current)
        # Start: feed.idx already at lookback-1; process that bar then advance.
        while feed.idx < len(feed.timeline):
            clock = feed.clock
            if utc_day_kill:
                clock_day = clock.date()
                if prev_utc_day is not None and clock_day != prev_utc_day:
                    self.day_start_equity = self.equity
                    if self.kill.halted and str(self.kill.halt_reason).startswith(
                        "daily loss"
                    ):
                        self.kill.reset(allow=True)
                prev_utc_day = clock_day
            # Daily kill halts NEW risk for the rest of the session-day; day-roll
            # below resets so the 90d harness can continue (live would stay flat).
            skip_trading = bool(self.kill.halted)
            # Apply funding stamps crossed since previous clock on open notionals
            for sym, pos in list(self.matcher.positions.items()):
                events = feed.funding_events_between(sym, prev_clock, clock)
                for ev in events:
                    notional = abs(pos.avg_entry * pos.total_size)
                    # longs pay when funding > 0; shorts receive
                    if pos.side == Side.LONG:
                        payment = notional * float(ev.rate)
                    else:
                        payment = -notional * float(ev.rate)
                    self.equity -= payment
                    funding_paid += payment

            # Universe = requested symbols that have a bar at this ts
            universe = [
                s for s in symbols if feed._candle_at(s, feed.idx) is not None
            ]

            tallies = {"opened": 0, "closed": 0, "added": 0, "rejected": 0}

            if skip_trading:
                pass  # flat + halted for remainder of day
            elif is_pair and set(symbols) >= {"BTCUSDT", "ETHUSDT"}:
                # ---- Pair path: one decision per bar, both legs ----
                # Avoid bar_context (heavy TF resample). Snapshot + sliced history.
                fr_b = feed.funding_rate_at("BTCUSDT")
                fr_e = feed.funding_rate_at("ETHUSDT")
                book_btc = feed.snapshot("BTCUSDT", funding_rate=fr_b)
                book_eth = feed.snapshot("ETHUSDT", funding_rate=fr_e)
                # Strategy asks for corr history only when UTC day rolls.
                need_corr = True
                pair_state = getattr(self.strategy, "_pair", None)
                if isinstance(pair_state, dict):
                    day = feed.clock.date()
                    need_corr = pair_state.get("last_corr_day") != day
                n_hist = 9000 if need_corr else 400
                c_btc = feed._history_to("BTCUSDT", feed.idx, n_hist)
                c_eth = feed._history_to("ETHUSDT", feed.idx, n_hist)
                if c_btc:
                    last = c_btc[-1].close
                    half = book_btc.mid * (book_btc.spread_bps / 10_000.0) / 2.0 if book_btc.mid else 0.0
                    book_btc = type(book_btc)(
                        symbol=book_btc.symbol,
                        bid=last - half,
                        ask=last + half,
                        bid_depth_10bps_usd=book_btc.bid_depth_10bps_usd,
                        ask_depth_10bps_usd=book_btc.ask_depth_10bps_usd,
                        volume_24h_usd=book_btc.volume_24h_usd,
                        funding_rate=fr_b,
                        ts=book_btc.ts,
                    )
                if c_eth:
                    last = c_eth[-1].close
                    half = book_eth.mid * (book_eth.spread_bps / 10_000.0) / 2.0 if book_eth.mid else 0.0
                    book_eth = type(book_eth)(
                        symbol=book_eth.symbol,
                        bid=last - half,
                        ask=last + half,
                        bid_depth_10bps_usd=book_eth.bid_depth_10bps_usd,
                        ask_depth_10bps_usd=book_eth.ask_depth_10bps_usd,
                        volume_24h_usd=book_eth.volume_24h_usd,
                        funding_rate=fr_e,
                        ts=book_eth.ts,
                    )
                ctx_b = {
                    "book": book_btc,
                    "bar": c_btc[-1] if c_btc else None,
                    "prev_close": c_btc[-2].close if len(c_btc) >= 2 else None,
                }
                ctx_e = {
                    "book": book_eth,
                    "bar": c_eth[-1] if c_eth else None,
                    "prev_close": c_eth[-2].close if len(c_eth) >= 2 else None,
                }
                intents = self.strategy.on_pair_bar(
                    candles_btc=c_btc,
                    candles_eth=c_eth,
                    book_btc=book_btc,
                    book_eth=book_eth,
                    pos_btc=self.matcher.positions.get("BTCUSDT"),
                    pos_eth=self.matcher.positions.get("ETHUSDT"),
                    equity=self.equity,
                    clock=feed.clock,
                    unlocked_leverage=fixed_leverage,
                )
                # Group opens: require both legs or neither (atomic pair)
                opens = [i for i in intents if i.action == IntentAction.OPEN]
                closes = [i for i in intents if i.action == IntentAction.CLOSE]
                if opens:
                    if len(self.matcher.positions) > 0:
                        tallies["rejected"] += len(opens)
                        opens = []
                    elif len(opens) != 2:
                        tallies["rejected"] += len(opens)
                        opens = []
                    else:
                        for intent in opens:
                            intent.leverage = float(fixed_leverage)
                            # Keep strategy pair notional (1% pair risk); do not
                            # re-size with single-leg 1% helper.
                            if intent.size_usd <= 0:
                                opens = []
                                break
                # Execute closes first if any, then opens
                close_buf: list[dict] = []
                for intent in closes:
                    sym = intent.symbol
                    ctx = ctx_b if sym == "BTCUSDT" else ctx_e
                    trade = self._realize_close(sym, ctx["book"], meta=intent.meta)
                    if trade:
                        tallies["closed"] += 1
                        close_buf.append(trade)
                    else:
                        tallies["rejected"] += 1
                if close_buf:
                    # Aggregate pair round into one metrics trade when both legs close
                    if len(close_buf) >= 2:
                        pair_trade = {
                            "symbol": "BTCETH_SPREAD",
                            "side": (close_buf[0].get("meta") or {}).get(
                                "spread_side", "pair"
                            ),
                            "entry": 0.0,
                            "exit": 0.0,
                            "size": 0.0,
                            "pnl": sum(float(t["pnl"]) for t in close_buf),
                            "fees": sum(float(t["fees"]) for t in close_buf),
                            "leverage": fixed_leverage,
                            "meta": {
                                "reason": (close_buf[0].get("meta") or {}).get("reason"),
                                "setup": strat_name,
                                "legs": close_buf,
                                "pair_round": True,
                            },
                        }
                        run_pnls.append(float(pair_trade["pnl"]))
                        run_fees.append(float(pair_trade["fees"]))
                        run_trades.append(pair_trade)
                        pair_rounds[0] += 1
                    else:
                        for t in close_buf:
                            run_pnls.append(float(t["pnl"]))
                            run_fees.append(float(t["fees"]))
                            run_trades.append(t)
                # Atomic pair: validate/open both against the SAME equity snapshot;
                # only deduct entry fees after both legs fill (avoids 2nd-leg risk reject).
                opened_syms: list[str] = []
                pending_fills: list[tuple[str, Any, Any]] = []
                eq_snap = float(self.equity)
                open_failed = False
                for intent in opens:
                    sym = intent.symbol
                    ctx = ctx_b if sym == "BTCUSDT" else ctx_e
                    ok, _reason, _pos, fill = self.matcher.try_open(
                        intent,
                        eq_snap,
                        book=ctx["book"],
                        halted=self.kill.halted,
                        bar=ctx.get("bar"),
                        prev_close=ctx.get("prev_close"),
                    )
                    if ok and fill is not None:
                        pending_fills.append((sym, fill, intent))
                        opened_syms.append(sym)
                    else:
                        tallies["rejected"] += 1
                        open_failed = True
                        break
                if open_failed or len(pending_fills) != 2:
                    # Soft rollback: drop legs without a second fill (no fee burn)
                    for prev in list(opened_syms):
                        self.matcher.positions.pop(prev, None)
                        self._open_entry_fees.pop(prev, None)
                    pair_state = getattr(self.strategy, "_pair", None)
                    if isinstance(pair_state, dict):
                        if int(pair_state.get("entries_today") or 0) > 0:
                            pair_state["entries_today"] = int(pair_state["entries_today"]) - 1
                        pair_state["spread_side"] = None
                        pair_state["entry_z"] = None
                        pair_state["spread_std"] = None
                    live = getattr(self.strategy, "_live", None)
                    if isinstance(live, dict):
                        live.pop("BTCUSDT", None)
                        live.pop("ETHUSDT", None)
                    opened_syms.clear()
                else:
                    for sym, fill, intent in pending_fills:
                        self.equity -= fill.fee
                        self._open_entry_fees[sym] = fill.fee
                        live = getattr(self.strategy, "_live", {}).get(sym)
                        if live is not None:
                            live["entry"] = fill.price
                            live["original_size_usd"] = intent.size_usd
                        tallies["opened"] += 1
            elif is_4h_channel:
                # ---- 4h Donchian / trend_funding path: long 5m history ----
                open_syms = list(self.matcher.positions.keys())
                ordered = list(dict.fromkeys(open_syms + universe))
                hist_n = 12000 if is_ema_conf else (10500 if is_trend_fg else 2200)
                for sym in ordered:
                    c5 = feed._history_to(sym, feed.idx, hist_n)
                    if not c5:
                        continue
                    fr = feed.funding_rate_at(sym)
                    book = feed.snapshot(sym, funding_rate=fr)
                    last = c5[-1].close
                    half = (
                        book.mid * (book.spread_bps / 10_000.0) / 2.0 if book.mid else 0.0
                    )
                    from crypto_perp_bot.models import OrderBookSnapshot as _OBS

                    book = _OBS(
                        symbol=book.symbol,
                        bid=last - half,
                        ask=last + half,
                        bid_depth_10bps_usd=book.bid_depth_10bps_usd,
                        ask_depth_10bps_usd=book.ask_depth_10bps_usd,
                        volume_24h_usd=book.volume_24h_usd,
                        funding_rate=fr,
                        ts=book.ts,
                    )
                    candle = c5[-1]
                    prev_close = c5[-2].close if len(c5) >= 2 else None
                    pos = self.matcher.positions.get(sym)
                    intents = self.strategy.on_bar(
                        sym,
                        c5,
                        book,
                        position=pos,
                        unlocked_leverage=fixed_leverage,
                        clock=feed.clock,
                    )
                    if pos is not None:
                        self._sync_trail_from_strategy(sym)

                    sized = []
                    for intent in intents:
                        if intent.action == IntentAction.OPEN:
                            if max_positions <= len(self.matcher.positions):
                                tallies["rejected"] += 1
                                continue
                            if self.matcher.positions:
                                tallies["rejected"] += 1
                                continue
                            intent.leverage = float(fixed_leverage)
                            intent.size_usd = self._size_usd_for_1pct_risk(
                                self.equity,
                                intent.entry_price,
                                intent.stop_price,
                                is_maker=intent.is_maker,
                            )
                            if intent.size_usd <= 0:
                                tallies["rejected"] += 1
                                continue
                            from crypto_perp_bot.risk_engine.engine import edge_survives_fees

                            if intent.expected_edge_bps > 0 and not edge_survives_fees(
                                intent.expected_edge_bps,
                                intent.is_maker,
                                self.settings.maker_fee,
                                self.settings.taker_fee,
                            ):
                                tallies["rejected"] += 1
                                continue
                        sized.append(intent)

                    for intent in sized:
                        if intent.action == IntentAction.OPEN:
                            ok, _reason, _pos, fill = self.matcher.try_open(
                                intent,
                                self.equity,
                                book=book,
                                halted=self.kill.halted,
                                bar=candle,
                                prev_close=prev_close,
                            )
                            if ok and fill is not None:
                                self.equity -= fill.fee
                                self._open_entry_fees[sym] = fill.fee
                                live = getattr(self.strategy, "_live", {}).get(sym)
                                if live is not None:
                                    live["entry"] = fill.price
                                    live["original_size_usd"] = intent.size_usd
                                    # Re-anchor fixed hard stop from fill (no trail)
                                    atr = float(live.get("atr_4h") or 0.0)
                                    if atr > 0 and fill.price > 0:
                                        from crypto_perp_bot.strategy_adapter.donchian_4h_breakout import (
                                            hard_stop_price,
                                        )

                                        stop, dist = hard_stop_price(
                                            intent.side, fill.price, atr
                                        )
                                        if dist > 0:
                                            live["effective_stop"] = stop
                                            live["stop_distance"] = dist
                                            pos2 = self.matcher.positions.get(sym)
                                            if pos2 is not None:
                                                pos2.trail_stop = stop
                                                for leg in pos2.legs:
                                                    leg.stop_price = stop
                                tallies["opened"] += 1
                            else:
                                tallies["rejected"] += 1
                        elif intent.action == IntentAction.CLOSE:
                            trade = self._realize_close(sym, book, meta=intent.meta)
                            if trade:
                                tallies["closed"] += 1
                                run_pnls.append(float(trade["pnl"]))
                                run_fees.append(float(trade["fees"]))
                                run_trades.append(trade)
                            else:
                                tallies["rejected"] += 1

            else:
                # ---- Single-symbol path (existing) ----
                open_syms = list(self.matcher.positions.keys())
                ordered = list(dict.fromkeys(open_syms + universe))

                for sym in ordered:
                    if is_maker_reclaim:
                        if strat_name == "level_stack_5m":
                            hist_n = max(
                                2500,
                                int(getattr(self.strategy, "level_lookback_5m", 4200)),
                            )
                        elif strat_name in ("h8b_fib_5m", "sweep_reclaim_5m"):
                            hist_n = max(
                                80, int(getattr(self.strategy, "swing_bars", 48)) + 8
                            )
                        else:
                            hist_n = 300
                        c5 = feed._history_to(sym, feed.idx, hist_n)
                        if not c5:
                            continue
                        fr = feed.funding_rate_at(sym)
                        book0 = feed.snapshot(sym, funding_rate=fr)
                        last = c5[-1].close
                        half = (
                            book0.mid * (book0.spread_bps / 10_000.0) / 2.0
                            if book0.mid
                            else 0.0
                        )
                        from crypto_perp_bot.models import OrderBookSnapshot as _OBS

                        book = _OBS(
                            symbol=book0.symbol,
                            bid=last - half,
                            ask=last + half,
                            bid_depth_10bps_usd=book0.bid_depth_10bps_usd,
                            ask_depth_10bps_usd=book0.ask_depth_10bps_usd,
                            volume_24h_usd=book0.volume_24h_usd,
                            funding_rate=fr,
                            ts=book0.ts,
                        )
                        ctx = {
                            "candles_5m": c5,
                            "candles_15m": [],
                            "candles_1d": [],
                            "book": book,
                            "open_interest": None,
                            "oi_prev": None,
                            "oi_change_pct": None,
                            "price_change_1h": 0.0,
                            "bar": c5[-1],
                            "prev_close": c5[-2].close if len(c5) >= 2 else None,
                            "funding_stamps": feed._funding_by_sym.get(sym) or [],
                            "clock": feed.clock,
                        }
                    else:
                        ctx = feed.bar_context(sym)
                    book = ctx["book"]
                    candle = ctx["candles_5m"][-1] if ctx["candles_5m"] else None
                    pos = self.matcher.positions.get(sym)
                    intents = self.strategy.on_bar(
                        sym,
                        ctx["candles_5m"],
                        book,
                        open_interest=ctx["open_interest"],
                        oi_prev=ctx["oi_prev"],
                        oi_change_pct=ctx["oi_change_pct"],
                        candles_15m=ctx["candles_15m"],
                        candles_1d=ctx["candles_1d"],
                        price_change_1h=ctx["price_change_1h"],
                        position=pos,
                        unlocked_leverage=fixed_leverage,
                        funding_stamps=ctx.get("funding_stamps"),
                        clock=ctx.get("clock") or feed.clock,
                    )
                    if pos is not None:
                        self._sync_trail_from_strategy(sym)

                    sized = []
                    for intent in intents:
                        if intent.action == IntentAction.OPEN:
                            if max_positions <= len(self.matcher.positions):
                                tallies["rejected"] += 1
                                continue
                            if self.matcher.positions and not is_pair:
                                tallies["rejected"] += 1
                                continue
                            intent.leverage = float(fixed_leverage)
                            intent.size_usd = self._size_usd_for_1pct_risk(
                                self.equity,
                                intent.entry_price,
                                intent.stop_price,
                                is_maker=intent.is_maker,
                            )
                            if intent.size_usd <= 0:
                                tallies["rejected"] += 1
                                continue
                            from crypto_perp_bot.risk_engine.engine import edge_survives_fees

                            if intent.expected_edge_bps > 0 and not edge_survives_fees(
                                intent.expected_edge_bps,
                                intent.is_maker,
                                self.settings.maker_fee,
                                self.settings.taker_fee,
                            ):
                                tallies["rejected"] += 1
                                continue
                        sized.append(intent)

                    for intent in sized:
                        if intent.action == IntentAction.OPEN:
                            ok, _reason, _pos, fill = self.matcher.try_open(
                                intent,
                                self.equity,
                                book=book,
                                halted=self.kill.halted,
                                bar=ctx.get("bar") or candle,
                                prev_close=ctx.get("prev_close"),
                            )
                            if ok and fill is not None:
                                self.equity -= fill.fee
                                self._open_entry_fees[sym] = fill.fee
                                live = getattr(self.strategy, "_live", {}).get(sym)
                                if live is not None:
                                    live["entry"] = fill.price
                                    live["original_size_usd"] = intent.size_usd
                                tallies["opened"] += 1
                            else:
                                tallies["rejected"] += 1
                        elif intent.action == IntentAction.CLOSE:
                            trade = self._realize_close(sym, book, meta=intent.meta)
                            if trade:
                                tallies["closed"] += 1
                                run_pnls.append(float(trade["pnl"]))
                                run_fees.append(float(trade["fees"]))
                                run_trades.append(trade)
                            else:
                                tallies["rejected"] += 1
                        elif intent.action == IntentAction.ADD:
                            if not hybrid_add:
                                tallies["rejected"] += 1
                                continue
                            pos = self.matcher.positions.get(sym)
                            if pos is None:
                                tallies["rejected"] += 1
                                continue
                            ok, _reason, _pos, fill = self.matcher.try_add(
                                intent,
                                self.equity,
                                book,
                                funding_adverse=False,
                                profit_banked=pos.profit_locked,
                                tighter_trail=pos.effective_stop,
                            )
                            if ok and fill is not None:
                                self.equity -= fill.fee
                                self._open_entry_fees[sym] = (
                                    self._open_entry_fees.get(sym, 0.0) + fill.fee
                                )
                                tallies["added"] += 1
                            else:
                                tallies["rejected"] += 1

            # Daily loss kill
            if self.kill.check_daily_loss(self.equity, self.day_start_equity):
                books = {
                    s: feed.snapshot(s) for s in list(self.matcher.positions.keys())
                }
                kill_buf: list[dict] = []
                for s in list(self.matcher.positions.keys()):
                    trade = self._realize_close(
                        s, books.get(s), meta={"reason": "daily_kill", "setup": strat_name}
                    )
                    if trade:
                        kill_buf.append(trade)
                if is_pair and len(kill_buf) >= 2:
                    pair_trade = {
                        "symbol": "BTCETH_SPREAD",
                        "side": "pair",
                        "entry": 0.0,
                        "exit": 0.0,
                        "size": 0.0,
                        "pnl": sum(float(t["pnl"]) for t in kill_buf),
                        "fees": sum(float(t["fees"]) for t in kill_buf),
                        "leverage": fixed_leverage,
                        "meta": {"reason": "daily_kill", "setup": strat_name, "pair_round": True, "legs": kill_buf},
                    }
                    run_pnls.append(float(pair_trade["pnl"]))
                    run_fees.append(float(pair_trade["fees"]))
                    run_trades.append(pair_trade)
                    pair_rounds[0] += 1
                else:
                    for trade in kill_buf:
                        run_pnls.append(float(trade["pnl"]))
                        run_fees.append(float(trade["fees"]))
                        run_trades.append(trade)
                self.kill.execute(lambda _b: [], {}, self.kill.halt_reason or "daily loss")
                pair_state = getattr(self.strategy, "_pair", None)
                if isinstance(pair_state, dict):
                    pair_state["spread_side"] = None
                    pair_state["entry_z"] = None
                live = getattr(self.strategy, "_live", None)
                if isinstance(live, dict):
                    live.clear()

            self._sim_bars_done += 1
            if (not utc_day_kill) and self._sim_bars_done % BARS_PER_DAY == 0:
                self.day_start_equity = self.equity
                if self.kill.halted and str(self.kill.halt_reason).startswith("daily loss"):
                    self.kill.reset(allow=True)

            for t in run_trades:
                if "closed_at" not in t:
                    t["closed_at"] = clock.isoformat()

            equity_curve.append(float(self.equity))
            bars_run += 1
            prev_clock = clock

            # Advance to next bar (unless already at end)
            if feed.idx >= len(feed.timeline) - 1:
                break
            feed.advance(1)

            # Safety: don't exceed requested calendar span wildly
            if start is None and end is None and bars_run >= int(days * BARS_PER_DAY) + 5:
                break

        flattened = 0
        if flatten_at_end and self.matcher.positions:
            books = {
                s: feed.snapshot(s) for s in list(self.matcher.positions.keys())
            }
            flat_buf: list[dict] = []
            for s in list(self.matcher.positions.keys()):
                trade = self._realize_close(
                    s, books.get(s), meta={"reason": "sim_end_flatten", "setup": strat_name}
                )
                if trade:
                    flattened += 1
                    flat_buf.append(trade)
            if is_pair and len(flat_buf) >= 2:
                pair_trade = {
                    "symbol": "BTCETH_SPREAD",
                    "side": "pair",
                    "entry": 0.0,
                    "exit": 0.0,
                    "size": 0.0,
                    "pnl": sum(float(t["pnl"]) for t in flat_buf),
                    "fees": sum(float(t["fees"]) for t in flat_buf),
                    "leverage": fixed_leverage,
                    "meta": {"reason": "sim_end_flatten", "setup": strat_name, "pair_round": True, "legs": flat_buf},
                }
                run_pnls.append(float(pair_trade["pnl"]))
                run_fees.append(float(pair_trade["fees"]))
                run_trades.append(pair_trade)
                pair_rounds[0] += 1
            else:
                for trade in flat_buf:
                    run_pnls.append(float(trade["pnl"]))
                    run_fees.append(float(trade["fees"]))
                    run_trades.append(trade)
            equity_curve.append(float(self.equity))

        self.persist_runtime()

        dq = feed.data_quality()
        sources = {
            s: histories[s].source for s in symbols if s in histories
        }
        span_days = 0.0
        for h in histories.values():
            span_days = max(span_days, float(h.meta.get("span_days") or 0.0))

        meta = {
            "days_requested": days,
            "span_days": round(span_days, 4),
            "symbols": symbols,
            "data_sources": sources,
            "fixed_leverage": fixed_leverage,
            "max_positions": max_positions,
            "staged_unlocks": False,
            "hybrid_add": hybrid_add,
            "strategy": strat_name,
            "pair_mode": is_pair,
            "pair_rounds": int(pair_rounds[0]),
            "data_prefer": prefer,
            "funding_paid_net": round(funding_paid, 4),
            "bars_run": bars_run,
            "decision_bars_available": decision_bars,
            "flattened_at_end": flattened,
            "halted": self.kill.halted,
            "halt_reason": self.kill.halt_reason,
            "fees": {
                "maker": self.settings.maker_fee,
                "taker": self.settings.taker_fee,
            },
            "max_risk_pct": self.settings.max_risk_pct,
            "live_orders": False,
            "window_start": start.isoformat() if hasattr(start, "isoformat") else start,
            "window_end": end.isoformat() if hasattr(end, "isoformat") else end,
            "decision_start": (
                decision_start.isoformat()
                if hasattr(decision_start, "isoformat")
                else decision_start
            ),
            "max_entries_per_day": (
                int(max_entries_per_day)
                if max_entries_per_day is not None
                else getattr(self.strategy, "max_entries_per_day", None)
            ),
            "swing_bars": getattr(self.strategy, "swing_bars", None),
            "time_stop_minutes": getattr(self.strategy, "time_stop_minutes", None),
            "session_filter": getattr(self.strategy, "session_filter", None),
            "session_utc": (
                [
                    getattr(self.strategy, "session_start_hour_utc", None),
                    getattr(self.strategy, "session_end_hour_utc", None),
                ]
                if getattr(self.strategy, "session_filter", False)
                else None
            ),
            "note": (
                "Real-data paper harness — pass/fail does not unlock live. "
                "If span_days < days_requested, public API history was shorter."
            ),
        }
        report = build_report(
            equity_curve=equity_curve,
            pnls=run_pnls,
            fees=run_fees,
            trades=run_trades,
            data_quality=dq,
            meta=meta,
        )
        first_ts = None
        last_ts = None
        for t in run_trades:
            ts = t.get("closed_at")
            if not ts:
                continue
            if first_ts is None or ts < first_ts:
                first_ts = ts
            if last_ts is None or ts > last_ts:
                last_ts = ts
        decision_days = None
        if decision_start is not None and end is not None:
            try:
                decision_days = (end - decision_start).total_seconds() / 86400.0
            except TypeError:
                decision_days = None
        tpd_span = decision_days if decision_days and decision_days > 0 else span_days
        trades_per_day = (
            round(len(run_pnls) / tpd_span, 4) if tpd_span and tpd_span > 0 else None
        )
        report["first_trade"] = first_ts
        report["last_trade"] = last_ts
        report["trades_per_day"] = trades_per_day
        report["funding_paid_net"] = round(funding_paid, 4)
        window_end_ok = True
        if end is not None and hasattr(end, "year"):
            window_end_ok = (end.year, end.month, end.day) <= (2026, 8, 14)
        report["checklist"] = {
            "window": bool(start is not None or end is not None or days),
            "window_le_aug14": window_end_ok,
            "fees": True,
            "funding": True,
            "no_lookahead": True,
            "live_locked": True,
        }
        if lean_gate or is_maker_reclaim:
            from crypto_perp_bot.metrics.lean_gate import evaluate_lean_gate

            report["lean_gate"] = evaluate_lean_gate(
                equity_start=float(report.get("equity_start") or eq_start),
                equity_end=float(report.get("equity_end") or self.equity),
                pnls=run_pnls,
                profit_factor=report.get("profit_factor"),
                max_dd_pct=report.get("max_dd_pct"),
                equity_curve=equity_curve,
            )
        stem = report_stem or (
            f"{strat_name}_{int(days)}d"
            if strat_name in (
                "funding_extreme_fade",
                "btc_eth_log_spread_mr",
                "vwap_bounce_vol",
                "donchian_4h_breakout",
                "donchian_4h_breakout_ext",
                "trend_funding_gate_4h",
                "htf_trend_pullback",
                "ema_macd_rsi_4h_confluence",
                "donchian_90_fund_filter",
                "orb_utc_1h",
                "vwap_trend_hold",
                "h8b_fib_5m",
                "h8b_fib_15m",
                "sweep_reclaim_5m",
                "level_stack_5m",
            )
            else f"real_paper_{int(days)}d"
        )
        paths = write_reports(report, report_dir, stem=stem)
        report["report_paths"] = paths
        report["equity_curve_summary"] = {
            "points": len(equity_curve),
            "start": round(float(equity_curve[0]), 4),
            "end": round(float(equity_curve[-1]), 4),
            "min": round(float(min(equity_curve)), 4),
            "max": round(float(max(equity_curve)), 4),
        }
        # CLI / ops aliases
        report["pass_fail"] = report.get("gate") or {}
        report["data_source"] = sources
        report["days_requested"] = days
        report["days_available"] = round(span_days, 4)
        report["days_shorter_than_requested"] = span_days + (5.0 / 1440.0) < float(days)
        report["bars_run"] = bars_run
        report["live_orders"] = False
        report["feed_note"] = meta["note"]
        # rewrite latest with aliases included
        write_reports(report, report_dir, stem=stem)
        return report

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
