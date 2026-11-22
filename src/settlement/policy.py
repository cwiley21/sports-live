"""Explicit settlement-source policy (D-07, ruling 13).

Settlement reads ESPN only, for every sport. This is a code artefact, not a setting: there is
NO runtime toggle, no environment or settings read here. Switching a sport to another source
later needs a code change plus regression coverage (tests/test_settlement_policy.py ties this
mapping to the modules settlement actually calls).
"""
from types import MappingProxyType

SETTLEMENT_SOURCE = MappingProxyType({"nfl": "espn", "nba": "espn", "mlb": "espn"})


def settlement_source(sport: str) -> str:
    """The provider key settlement reads for `sport`; KeyError for an unknown sport."""
    return SETTLEMENT_SOURCE[sport]
