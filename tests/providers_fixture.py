"""Test-only fixture providers (fixture_a / fixture_b) backed by tests/fixtures/providers/*.json.

Never discovered in production: they live outside src.providers and are registered only by
install(), which returns a restore callable.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from src.providers import capabilities, registry
from src.providers.base import (
    ANALYTICS,
    SCORES,
    SPORTS,
    AnalyticsBatch,
    FinalScore,
    ProviderSpec,
)

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "providers"
# final records whose game row is not in the fixture (case l second game) are NBA
_UNKNOWN_GAME_SPORT = {"B-G2": "nba"}
PAGE_SIZE = 1


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURE_DIR / f"{name}.json").read_text(encoding="utf-8"))


def _dt(value):
    return datetime.fromisoformat(value) if value else None


class _FixtureProvider:
    key = ""

    def __init__(self, access_class: str = "public"):
        self.access_class = access_class
        self._data = load_fixture(self.key)

    # ---- data loaders (original 11-04 fixture API)
    def records(self, entity_type: str) -> list:
        return [dict(r) for r in self._data.get(entity_type, [])]

    def reimport_records(self) -> list:
        return [dict(r) for r in self._data.get("reimport", [])]

    def _game_sport(self, game_key: str) -> str:
        for game in self._data.get("games", []):
            if game["provider_key"] == game_key:
                return game["sport"]
        return _UNKNOWN_GAME_SPORT.get(game_key, "nfl")

    def _game(self, game_key: str) -> dict:
        for game in self._data.get("games", []):
            if game["provider_key"] == game_key:
                return game
        return {}

    def _scores(self, rows, sport, game_keys=None) -> list:
        out = []
        for row in rows:
            key = row["game_key"]
            if self._game_sport(key) != sport or (game_keys is not None and key not in game_keys):
                continue
            game = self._game(key)
            out.append(FinalScore(
                provider_game_key=key,
                sport=sport,
                home_score=int(row["home_score"]),
                away_score=int(row["away_score"]),
                home_label=game.get("home_team_abbr", ""),
                away_label=game.get("away_team_abbr", ""),
            ))
        return out

    def final_scores(self, sport: str, game_keys=None) -> list:
        return self._scores(self._data.get("finals", []), sport, game_keys)

    def corrections(self) -> list:
        return [dict(r) for r in self._data.get("corrections", [])]

    def metric_rows(self) -> list:
        return [dict(r) for r in self._data.get("metrics", [])]

    # ---- async ports (local data, no network)
    async def fetch_final_scores(self, sport, game_keys=None, *, request_context) -> list:
        await request_context.before_request(0)
        return self.final_scores(sport, game_keys)

    async def fetch_analytics(self, sport, *, partition_key, cursor, request_context) -> AnalyticsBatch:
        await request_context.before_request(0)
        rows = [m for m in self.metric_rows() if str(m["season"]) == str(partition_key)]
        start = int((cursor or {}).get("offset", 0))
        page = rows[start:start + PAGE_SIZE]
        end = start + len(page)
        done = end >= len(rows)
        out = tuple({
            "metric_key": m["metric"],
            "source_key": self.key,
            "sport": sport,
            "entity_type": "player",
            "entity_key": m["player_key"],
            "scope": "season",
            "period_key": str(m["season"]),
            "value_num": m["value"],
            "sample_size": m["n"],
            "source_as_of": _dt(m["source_as_of"]),
            "fetched_at": _dt(m["fetched_at"]),
            "available_at": _dt(m["fetched_at"]),
            "source_ref": f"{self.key}:{m['player_key']}:{m['metric']}:{m['season']}",
        } for m in page)
        return AnalyticsBatch(rows=out, next_cursor={"offset": end}, done=done)


class FixtureProviderA(_FixtureProvider):
    key = "fixture_a"


class FixtureProviderB(_FixtureProvider):
    key = "fixture_b"


def make_spec(provider: _FixtureProvider, *, access_class: str = "public") -> ProviderSpec:
    return ProviderSpec(
        key=provider.key,
        label=f"Fixture {provider.key[-1].upper()}",
        capabilities=frozenset({SCORES, ANALYTICS}),
        sports=frozenset(SPORTS),
        enabled_setting=None,
        credential_settings=(),
        access_class=access_class,
        pool=provider.key,
        breaker_name=provider.key,
        adapter=provider,
    )


def install(register_routes: bool = True, *, b_access_class: str = "public"):
    """Register both fixture providers; return a callable that restores registry/route state."""
    registry.ensure_loaded()
    reg_state, route_state = registry.snapshot_state(), capabilities.snapshot_state()
    for provider in (FixtureProviderA(), FixtureProviderB(b_access_class)):
        spec = registry.register_provider(make_spec(provider, access_class=provider.access_class))
        if register_routes:
            for sport in SPORTS:
                for capability in spec.capabilities:
                    capabilities.add_route(sport, capability, spec.key)

    def restore() -> None:
        registry.restore_state(reg_state)
        capabilities.restore_state(route_state)

    return restore
