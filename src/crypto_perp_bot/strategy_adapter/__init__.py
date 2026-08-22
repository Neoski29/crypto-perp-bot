from .base import StrategyAdapter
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
    PlaceholderMomentumStrategy.name: PlaceholderMomentumStrategy,
}


def build_strategy(name: str, **kwargs):
    """Construct a strategy by CLI/registry name."""
    key = (name or VwapFundingStrategy.name).strip().lower()
    cls = STRATEGIES.get(key)
    if cls is None:
        known = ", ".join(sorted(STRATEGIES))
        raise ValueError(f"unknown strategy {name!r}; known: {known}")
    return cls(**kwargs)


__all__ = [
    "StrategyAdapter",
    "PlaceholderMomentumStrategy",
    "VwapFundingStrategy",
    "FundingExtremeFade",
    "STRATEGIES",
    "build_strategy",
    "be_plus_fees_stop",
    "clamp_stop",
    "trail_stop_at_r",
]
