"""The Odds API provider spec. Serves odds (not one of the five Phase 11 capabilities): no routes."""
from src.providers import registry
from src.providers.base import SPORTS, ProviderSpec


def register() -> None:
    registry.register_provider(ProviderSpec(
        key="odds_api",
        label="The Odds API",
        capabilities=frozenset(),
        sports=frozenset(SPORTS),
        enabled_setting=None,
        credential_settings=("odds_api_key",),
        access_class="public",
        pool="odds_api",
        breaker_name="odds_api",
        aliases=("the_odds_api", "live_odds_api"),
        budget_kind="provider_reported",
        budget_cap_setting="live_odds_api_credit_cap_per_month",
        budget_period="month",
    ))
