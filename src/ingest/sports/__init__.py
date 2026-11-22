"""Sport parser registry. nba registered here; nfl and mlb are registered as well."""
from __future__ import annotations

from importlib import import_module

from src.ingest.sports.base import SportParser

# sport -> (module path, attribute holding the parser instance)
_PARSERS: dict[str, tuple[str, str]] = {
    "nba": ("src.ingest.sports.nba", "PARSER"),
    "nfl": ("src.ingest.sports.nfl", "PARSER"),
    "mlb": ("src.ingest.sports.mlb", "PARSER"),
}


def get_parser(sport: str) -> SportParser:
    try:
        module, attr = _PARSERS[sport.lower()]
    except KeyError:
        raise KeyError(f"No ingest parser registered for sport {sport!r}") from None
    return getattr(import_module(module), attr)
