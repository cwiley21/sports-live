"""stats.nba.com provider (Phase 14): public, keyless, ANALYTICS-only NBA data, off by default.

Only http.py may call stats.nba.com. Registration copies the nflverse shape. The capability route
is appended after Sportradar (D-03: Sportradar wins where both serve a metric); provider packages
load alphabetically, so `sportradar` registers before `stats_nba` and the order is
("sportradar", "nba_stats"). tests/test_nba_stats_provider.py asserts it rather than trusting it.
"""
from src.providers import capabilities, registry
from src.providers.base import ANALYTICS, ProviderSpec
from src.providers.stats_nba.adapter import StatsNbaAdapter


def register() -> None:
    registry.register_provider(ProviderSpec(
        key="nba_stats",
        label="stats.nba.com (unofficial)",
        capabilities=frozenset({ANALYTICS}),
        sports=frozenset({"nba"}),
        enabled_setting="nba_stats_enabled",
        credential_settings=(),
        access_class="public",
        pool="nba_stats",
        breaker_name="nba_stats",
        budget_kind=None,
        adapter=StatsNbaAdapter(),
    ))
    capabilities.add_route("nba", ANALYTICS, "nba_stats")
