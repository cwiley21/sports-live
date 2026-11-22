"""Registers the Sportradar NBA advanced-stat metrics (catalog in nba_sportradar_catalog).

Registration itself lives in nba_advanced.register_nba_metrics(), the single owner of every NBA
metric binding list, so the load order of the metric modules cannot drop a binding.
"""
from __future__ import annotations

from src.analytics import registry  # noqa: F401  (kept: tests and callers import it from here)
from src.analytics.metrics.nba_sportradar_catalog import CATALOG  # noqa: F401
from src.analytics.metrics.nba_advanced import DERIVED, SPORTRADAR  # noqa: F401  (one shared set of binding objects)


def register() -> None:
    from src.analytics.metrics.nba_advanced import register_nba_metrics

    register_nba_metrics()
