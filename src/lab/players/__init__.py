"""Player-stat targets for the spec-driven engine (plan 15.1-19).

Importing this package registers the player feature catalog with `src.lab.spec` and the player adapters for NBA
and NFL with `src.lab.adapters`. `validate_spec` imports it lazily for any player target, and the engine imports
it at load, so every process (API, worker, child) sees the same registrations.
"""
from src.lab.spec import register_entity_catalog

from src.lab.players.catalog import player_catalog

register_entity_catalog("player", player_catalog)

from src.lab.players import adapter as _adapter  # noqa: E402,F401  (registers the adapters)
