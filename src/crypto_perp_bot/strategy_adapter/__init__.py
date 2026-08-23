from .base import StrategyAdapter
from .btc_eth_log_spread_mr import BtcEthLogSpreadMR
from .vwap_bounce_vol import VwapBounceVol
from .htf_trend_pullback import HtfTrendPullback
from .donchian_4h_breakout import Donchian4hBreakout
from .donchian_4h_breakout_ext import Donchian4hBreakoutExt
from .trend_funding_gate_4h import TrendFundingGate4h
from .ema_macd_rsi_4h_confluence import EmaMacdRsi4hConfluence
from .donchian_90_fund_filter import Donchian90FundFilter
from .orb_utc_1h import OrbUtc1h
from .vwap_trend_hold import VwapTrendHold
from .h8b_fib_15m import H8bFib15m
from .h8b_fib_5m import H8bFib5m
from .sweep_reclaim_5m import SweepReclaim5m
from .level_stack_5m import LevelStack5m
from .funding_extreme_fade import FundingExtremeFade
from .placeholder import PlaceholderMomentumStrategy
from .vwap_funding import (
    VwapFundingStrategy,
    be_plus_fees_stop,
    clamp_stop,
    trail_stop_at_r,
)

STRATEGIES = {
    VwapFundingStrategy.name: VwapFundingStrategy,
    FundingExtremeFade.name: FundingExtremeFade,
    BtcEthLogSpreadMR.name: BtcEthLogSpreadMR,
    VwapBounceVol.name: VwapBounceVol,
    HtfTrendPullback.name: HtfTrendPullback,
    Donchian4hBreakout.name: Donchian4hBreakout,
    Donchian4hBreakoutExt.name: Donchian4hBreakoutExt,
    TrendFundingGate4h.name: TrendFundingGate4h,
    EmaMacdRsi4hConfluence.name: EmaMacdRsi4hConfluence,
    Donchian90FundFilter.name: Donchian90FundFilter,
    OrbUtc1h.name: OrbUtc1h,
    VwapTrendHold.name: VwapTrendHold,
    H8bFib15m.name: H8bFib15m,
    H8bFib5m.name: H8bFib5m,
    SweepReclaim5m.name: SweepReclaim5m,
    LevelStack5m.name: LevelStack5m,
    PlaceholderMomentumStrategy.name: PlaceholderMomentumStrategy,
}


def build_strategy(name: str, **kwargs):
    """Construct a strategy by CLI/registry name."""
    key = (name or VwapFundingStrategy.name).strip().lower()
    cls = STRATEGIES.get(key)
    if cls is None:
        known = ", ".join(sorted(STRATEGIES))
        raise ValueError(f"unknown strategy {name!r}; known: {known}")
    # Pair MR / fade strategies do not take arbitrary Vwap knobs
    if cls is BtcEthLogSpreadMR:
        allowed = {
            "leverage",
            "taker_fee",
            "maker_fee",
            "allow_hybrid_add",
            "size_usd",
        }
        kwargs = {k: v for k, v in kwargs.items() if k in allowed}
    elif cls is VwapBounceVol:
        allowed = {
            "leverage",
            "taker_fee",
            "maker_fee",
            "allow_hybrid_add",
            "size_usd",
        }
        kwargs = {k: v for k, v in kwargs.items() if k in allowed}
    elif cls in (Donchian4hBreakout, Donchian4hBreakoutExt):
        allowed = {
            "leverage",
            "taker_fee",
            "maker_fee",
            "allow_hybrid_add",
            "size_usd",
            "risk_pct",
        }
        kwargs = {k: v for k, v in kwargs.items() if k in allowed}
    elif cls is TrendFundingGate4h:
        allowed = {
            "leverage",
            "taker_fee",
            "maker_fee",
            "allow_hybrid_add",
            "size_usd",
            "risk_pct",
        }
        kwargs = {k: v for k, v in kwargs.items() if k in allowed}
    elif cls is HtfTrendPullback:
        allowed = {
            "leverage",
            "taker_fee",
            "maker_fee",
            "allow_hybrid_add",
            "size_usd",
            "risk_pct",
        }
        kwargs = {k: v for k, v in kwargs.items() if k in allowed}
    elif cls is EmaMacdRsi4hConfluence:
        allowed = {
            "leverage",
            "taker_fee",
            "maker_fee",
            "allow_hybrid_add",
            "size_usd",
            "risk_pct",
        }
        kwargs = {k: v for k, v in kwargs.items() if k in allowed}
    elif cls is Donchian90FundFilter:
        allowed = {
            "leverage",
            "taker_fee",
            "maker_fee",
            "allow_hybrid_add",
            "size_usd",
            "risk_pct",
        }
        kwargs = {k: v for k, v in kwargs.items() if k in allowed}
    elif cls is OrbUtc1h:
        allowed = {
            "leverage",
            "taker_fee",
            "maker_fee",
            "allow_hybrid_add",
            "size_usd",
            "risk_pct",
        }
        kwargs = {k: v for k, v in kwargs.items() if k in allowed}
    elif cls is VwapTrendHold:
        allowed = {
            "leverage",
            "taker_fee",
            "maker_fee",
            "allow_hybrid_add",
            "size_usd",
            "risk_pct",
        }
        kwargs = {k: v for k, v in kwargs.items() if k in allowed}
    elif cls is H8bFib15m or cls is H8bFib5m or cls is SweepReclaim5m or cls is LevelStack5m:
        allowed = {
            "leverage",
            "taker_fee",
            "maker_fee",
            "allow_hybrid_add",
            "size_usd",
            "risk_pct",
            "max_entries_per_day",
            "time_stop_minutes",
            "swing_bars",
            "session_filter",
            "session_start_hour_utc",
            "session_end_hour_utc",
        }
        kwargs = {k: v for k, v in kwargs.items() if k in allowed}
    return cls(**kwargs)


__all__ = [
    "StrategyAdapter",
    "PlaceholderMomentumStrategy",
    "VwapFundingStrategy",
    "FundingExtremeFade",
    "BtcEthLogSpreadMR",
    "VwapBounceVol",
    "HtfTrendPullback",
    "Donchian4hBreakout",
    "Donchian4hBreakoutExt",
    "TrendFundingGate4h",
    "EmaMacdRsi4hConfluence",
    "Donchian90FundFilter",
    "OrbUtc1h",
    "VwapTrendHold",
    "H8bFib15m",
    "H8bFib5m",
    "SweepReclaim5m",
    "LevelStack5m",
    "STRATEGIES",
    "build_strategy",
    "be_plus_fees_stop",
    "clamp_stop",
    "trail_stop_at_r",
]
