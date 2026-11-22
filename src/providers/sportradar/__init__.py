"""Sportradar NBA provider: restricted, budgeted, ANALYTICS-only (off by default)."""
from src.providers import capabilities, registry
from src.providers.base import ANALYTICS, ProviderSpec
from src.providers.sportradar.adapter import SportradarAdapter


def register() -> None:
    registry.register_provider(ProviderSpec(
        key="sportradar",
        label="Sportradar (trial)",
        capabilities=frozenset({ANALYTICS}),
        sports=frozenset({"nba"}),
        enabled_setting="sportradar_enabled",
        credential_settings=("sportradar_api_key",),
        access_class="restricted",
        pool="sportradar",
        breaker_name="sportradar",
        budget_kind="persisted_counter",
        budget_cap_setting="sportradar_daily_call_cap",
        budget_period="day",
        adapter=SportradarAdapter(),
        request_costs={"fetch_analytics": 1},
    ))
    capabilities.add_route("nba", ANALYTICS, "sportradar")
