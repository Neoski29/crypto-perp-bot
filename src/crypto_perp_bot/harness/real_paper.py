"""Compatibility wrapper: real-data harness lives on PerpBot.run_paper_real."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from crypto_perp_bot.bot import PerpBot
from crypto_perp_bot.config.settings import Settings, get_settings
from crypto_perp_bot.metrics.real_report import write_reports as _write_reports


def run_real_paper_harness(
    *,
    days: float = 90,
    symbols: Optional[list[str]] = None,
    settings: Optional[Settings] = None,
    flatten_at_end: bool = True,
    force_refresh: bool = False,
    **_: Any,
) -> dict[str, Any]:
    _ = force_refresh  # cache bypass handled inside historical loader when wired
    settings = settings or get_settings()
    bot = PerpBot(settings=settings, seed=0)
    return bot.run_paper_real(
        days=float(days),
        symbols=symbols or ["BTCUSDT", "ETHUSDT"],
        flatten_at_end=flatten_at_end,
    )


def write_reports(report: dict[str, Any], reports_dir: Path, stem: str = "real_paper_latest"):
    return _write_reports(report, Path(reports_dir), stem=stem)
