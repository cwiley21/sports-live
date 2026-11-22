"""nflverse provider: public, keyless, ANALYTICS-only NFL data (off by default)."""
from src.providers import capabilities, registry
from src.providers.base import ANALYTICS, ProviderSpec
from src.providers.nflverse.adapter import NflverseAdapter


def register() -> None:
    registry.register_provider(ProviderSpec(
        key="nflverse",
        label="nflverse",
        capabilities=frozenset({ANALYTICS}),
        sports=frozenset({"nfl"}),
        enabled_setting="nflverse_enabled",
        credential_settings=(),
        access_class="public",
        pool="nflverse",
        breaker_name="nflverse",
        budget_kind=None,
        adapter=NflverseAdapter(),
    ))
    capabilities.add_route("nfl", ANALYTICS, "nflverse")
