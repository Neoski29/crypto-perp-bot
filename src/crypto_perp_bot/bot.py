"""Orchestrator wiring market data, strategy, risk, paper execution, learning, kill switch."""

from __future__ import annotations

from typing import Any, Optional

from crypto_perp_bot.config.settings import Settings, get_settings
from crypto_perp_bot.execution.mexc_stub import MexcClientStub
from crypto_perp_bot.execution.paper import PaperMatcher
from crypto_perp_bot.kill_switch.switch import KillSwitch
from crypto_perp_bot.learning_loop.loop import LearningLoop
from crypto_perp_bot.market_data.feed import PaperFeed, select_universe, passes_universe_gates
from crypto_perp_bot.persistence.store import Store
from crypto_perp_bot.risk_engine.engine import RiskEngine
from crypto_perp_bot.strategy_adapter.vwap_funding import VwapFundingStrategy


class PerpBot:
    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings or get_settings()
        if self.settings.execution_mode != "paper":
            # Soft note: live placement still blocked in MexcClientStub
            pass
        self.store = Store(self.settings.resolved_db_path())
        self.feed = PaperFeed()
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

    def persist_runtime(self) -> None:
        self.store.set_meta("equity", str(self.equity))
        self.store.set_meta("day_start_equity", str(self.day_start_equity))
        self.store.set_meta("unlocked_leverage", str(self.risk.unlocked_leverage))
        self.store.set_meta("halted", "true" if self.kill.halted else "false")
        self.store.set_meta("halt_reason", self.kill.halt_reason)
        self.learning.save()

    def status(self) -> dict[str, Any]:
        universe = select_universe(
            self.feed,
            closed_trade_count=self.store.closed_trade_count(),
            max_spread_bps=self.settings.max_spread_bps,
            min_depth_usd=self.settings.min_depth_usd_10bps,
        )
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
            "open_positions": list(self.matcher.positions.keys()),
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

    def trigger_kill(self, reason: str = "manual") -> dict[str, Any]:
        books = {
            sym: self.feed.snapshot(sym) for sym in list(self.matcher.positions.keys())
        }
        result = self.kill.execute(self.matcher.flatten_all, books, reason)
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
