"""ESPN provider: default feed for scores, box scores, injuries and rosters."""
from src.providers import capabilities, registry
from src.providers.base import (
    BOX_SCORE,
    GAME_SUMMARY,
    INJURIES,
    LIVE_BOXSCORE,
    LIVE_PLAYS,
    LIVE_SCOREBOARD,
    ROSTER,
    SCORES,
    SPORTS,
    ProviderSpec,
)
from src.providers.espn.adapter import EspnAdapter

# Ingest is declared behind the capability layer by reference only (ruling 12); not imported here.
INGEST_CLIENT = "src.ingest.espn_client:EspnIngestClient"
INGEST_PARSERS = "src.ingest.sports:get_parser"

_CAPS = (SCORES, BOX_SCORE, INJURIES, ROSTER, LIVE_SCOREBOARD, GAME_SUMMARY, LIVE_PLAYS, LIVE_BOXSCORE)


def register() -> None:
    registry.register_provider(ProviderSpec(
        key="espn",
        label="ESPN",
        capabilities=frozenset(_CAPS),
        sports=frozenset(SPORTS),
        enabled_setting=None,
        credential_settings=(),
        access_class="public",
        pool="espn",
        breaker_name="espn",
        aliases=("live_espn",),
        default_feed=True,
        adapter=EspnAdapter(),
    ))
    for sport in SPORTS:
        for capability in _CAPS:
            capabilities.add_route(sport, capability, "espn")
