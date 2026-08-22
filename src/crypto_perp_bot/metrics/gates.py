"""Gate helpers — re-export from report for import compatibility."""
from crypto_perp_bot.metrics.report import (
    evaluate_paper_gate as evaluate_gates,
    expectancy_after_fee_stress,
    profit_factor,
)

__all__ = ["evaluate_gates", "expectancy_after_fee_stress", "profit_factor"]
