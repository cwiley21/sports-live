"""Callable ESPN ports over the existing sport readers (lazy imports, behaviour unchanged).

ESPN has no budget: each entry awaits request_context.before_request(0), a no-op for the
unbudgeted context. Transport timeouts, connect failures and 5xx responses are wrapped in
ProviderTransientError; validation/parse errors propagate.
"""
from __future__ import annotations

import importlib
from typing import Optional

import httpx

from src.providers.base import FinalScore, ProviderTransientError

_MODULES = {"nfl": "src.data.nfl", "nba": "src.data.nba", "mlb": "src.data.mlb"}
_TRANSIENT = (httpx.TimeoutException, httpx.ConnectError, httpx.NetworkError)


def _reader(sport: str):
    if sport not in _MODULES:
        raise ValueError(f"unsupported sport {sport!r}")
    return importlib.import_module(_MODULES[sport])


def _require(value, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value


def _wrap(exc: Exception) -> ProviderTransientError:
    return ProviderTransientError(f"ESPN transport failure: {type(exc).__name__}")


async def _call(coro_factory):
    try:
        return await coro_factory()
    except _TRANSIENT as exc:
        raise _wrap(exc) from exc
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code >= 500:
            raise _wrap(exc) from exc
        raise


def _label(team: Optional[dict]) -> str:
    team = team or {}
    return str(team.get("displayName") or team.get("name") or team.get("abbreviation") or "")


class EspnAdapter:
    async def fetch_final_scores(self, sport: str, game_keys: Optional[list] = None, *, request_context) -> list:
        reader = _reader(sport)
        await request_context.before_request(0)
        board = await _call(lambda: reader.get_scoreboard())
        wanted = None if game_keys is None else {str(k) for k in game_keys}
        out = []
        for game in board.get("games", []):
            if (game.get("status") or {}).get("state") != "post":
                continue
            gid = str(game.get("id"))
            if wanted is not None and gid not in wanted:
                continue
            home, away = game.get("homeTeam") or {}, game.get("awayTeam") or {}
            out.append(FinalScore(
                provider_game_key=gid, sport=sport,
                home_score=int(home.get("score") or 0), away_score=int(away.get("score") or 0),
                home_label=_label(home), away_label=_label(away),
            ))
        return out

    async def fetch_box_score(self, sport: str, game_key: str, *, request_context) -> dict:
        reader = _reader(sport)
        _require(game_key, "game_key")
        await request_context.before_request(0)
        return await _call(lambda: reader.get_boxscore(game_key))

    async def fetch_injuries(self, sport: str, game_key: str, *, request_context) -> list:
        """Flattened injury rows; each row gains a 'side' key ('home' or 'away')."""
        reader = _reader(sport)
        _require(game_key, "game_key")
        await request_context.before_request(0)
        summary = await _call(lambda: reader.get_game_summary(game_key))
        grouped = summary.get("injuries") or {}
        rows = []
        for side in ("home", "away"):
            for row in grouped.get(side, []) or []:
                rows.append({**row, "side": side})
        return rows

    async def fetch_roster(self, sport: str, team_key: str, *, request_context) -> list:
        reader = _reader(sport)
        _require(team_key, "team_key")
        await request_context.before_request(0)
        return await _call(lambda: reader.get_team_roster(team_key))
