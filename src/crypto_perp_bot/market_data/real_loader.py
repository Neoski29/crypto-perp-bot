"""Compatibility shim — prefer historical.load_symbol_history / real_fetch."""

from crypto_perp_bot.market_data.historical import (
    FundingStamp,
    SymbolHistory as SymbolSeries,
    load_symbol_history as load_symbol_series,
    load_universe_history,
    resample_ohlcv,
)

__all__ = [
    "FundingStamp",
    "SymbolSeries",
    "load_symbol_series",
    "load_universe_history",
    "resample_ohlcv",
]
