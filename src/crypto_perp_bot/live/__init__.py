"""H8b live path — ccxt.mexc swap only, hard caps, no withdraw."""

from crypto_perp_bot.live.caps import (
    LIVE_CAPS,
    LIVE_DAILY_KILL_PCT,
    LIVE_MAKER_FEE,
    LIVE_MAX_LEVERAGE,
    LIVE_MIN_AVAILABLE_MARGIN_TO_ENTER,
    LIVE_MIN_STOP_PCT,
    LIVE_RISK_PCT,
    LIVE_SIGNAL,
    LIVE_STRATEGY_ID,
    LIVE_SYMBOL,
    LIVE_TAKER_FEE,
    EntryGateDecision,
    evaluate_live_entry,
    required_margin_for_2pct,
    required_notional_for_2pct,
)

__all__ = [
    "LIVE_CAPS",
    "LIVE_DAILY_KILL_PCT",
    "LIVE_MAKER_FEE",
    "LIVE_MAX_LEVERAGE",
    "LIVE_MIN_AVAILABLE_MARGIN_TO_ENTER",
    "LIVE_MIN_STOP_PCT",
    "LIVE_RISK_PCT",
    "LIVE_SIGNAL",
    "LIVE_STRATEGY_ID",
    "LIVE_SYMBOL",
    "LIVE_TAKER_FEE",
    "EntryGateDecision",
    "evaluate_live_entry",
    "required_margin_for_2pct",
    "required_notional_for_2pct",
]
