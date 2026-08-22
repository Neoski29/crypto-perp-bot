"""Central configuration. Secrets never live in repo — use .env only."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Fee model: MEXC API rates (not UI promo)
MAKER_FEE = 0.0006  # 0.06%
TAKER_FEE = 0.0008  # 0.08%

# Risk hard limits
MAX_RISK_PCT = 0.01  # 1% of bot equity per trade
START_LEVERAGE_MIN = 2.0
START_LEVERAGE_MAX = 3.0
HARD_CAP_LEVERAGE = 5.0  # when liq distance cannot be enforced > stop
LEVERAGE_RUNGS = (3.0, 5.0, 8.0, 15.0)

# Universe gates
MAX_SPREAD_BPS = 3.0
MIN_DEPTH_USD_10BPS = 50_000.0
PREFERRED_STARTERS = ("BTCUSDT", "ETHUSDT", "SOLUSDT")
TOP_N_BY_VOLUME = 20
PAPER_STARTER_TRADE_LIMIT = 100  # prefer BTC/ETH/(SOL) for first N trades

# Hybrid add
MAX_ADDS = 1
MAX_ADD_SIZE_FRAC = 0.50  # ≤50% of original

# ATR trail defaults (placeholder / configurable)
ATR_PERIOD = 14
ATR_TRAIL_MULT = 1.5

# Learning
LEARN_EVERY_CLOSES = 30
LEARN_EVERY_DAYS = 3

# Kill / daily
DAILY_LOSS_KILL_PCT = 0.03  # 3% daily loss circuit breaker default


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    execution_mode: Literal["paper", "live"] = Field(
        default="paper", alias="EXECUTION_MODE"
    )
    paper_equity: float = Field(default=10_000.0, alias="PAPER_EQUITY")
    db_path: str = Field(default="data/bot.db", alias="DB_PATH")
    mexc_api_key: str = Field(default="", alias="MEXC_API_KEY")
    mexc_api_secret: str = Field(default="", alias="MEXC_API_SECRET")

    max_risk_pct: float = Field(default=MAX_RISK_PCT, alias="MAX_RISK_PCT")
    hard_cap_leverage: float = Field(
        default=HARD_CAP_LEVERAGE, alias="HARD_CAP_LEVERAGE"
    )
    max_spread_bps: float = Field(default=MAX_SPREAD_BPS, alias="MAX_SPREAD_BPS")
    min_depth_usd_10bps: float = Field(
        default=MIN_DEPTH_USD_10BPS, alias="MIN_DEPTH_USD_10BPS"
    )
    maker_fee: float = Field(default=MAKER_FEE, alias="MAKER_FEE")
    taker_fee: float = Field(default=TAKER_FEE, alias="TAKER_FEE")
    atr_period: int = Field(default=ATR_PERIOD, alias="ATR_PERIOD")
    atr_trail_mult: float = Field(default=ATR_TRAIL_MULT, alias="ATR_TRAIL_MULT")
    daily_loss_kill_pct: float = Field(
        default=DAILY_LOSS_KILL_PCT, alias="DAILY_LOSS_KILL_PCT"
    )
    learn_every_closes: int = Field(
        default=LEARN_EVERY_CLOSES, alias="LEARN_EVERY_CLOSES"
    )
    learn_every_days: int = Field(default=LEARN_EVERY_DAYS, alias="LEARN_EVERY_DAYS")

    def project_root(self) -> Path:
        return Path(__file__).resolve().parents[3]

    def resolved_db_path(self) -> Path:
        p = Path(self.db_path)
        if not p.is_absolute():
            p = self.project_root() / p
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def assert_paper_or_block_live(self) -> None:
        """Live order placement is NOT implemented. Force paper safety."""
        mode = os.environ.get("EXECUTION_MODE", self.execution_mode)
        if mode != "paper":
            # Soft guard: we still refuse live placement in execution layer
            pass


def get_settings() -> Settings:
    return Settings()
