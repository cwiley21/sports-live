"""Callable ESPN ports over the existing sport readers (lazy imports, behaviour unchanged).

ESPN has no budget: each entry awaits request_context.before_request(0), a no-op for the
unbudgeted context. Transport timeouts, connect failures and 5xx responses are wrapped in
ProviderTransientError; validation/parse errors propagate.
"""
from __future__ import annotations

import importlib
import json
from typing import Optional

import httpx

from src.providers.base import FinalScore, ProviderRefused, ProviderThrottled, ProviderTransientError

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


async def _call_live(coro_factory):
    """Live-path classifier: every ESPN outage class becomes a ProviderTransientError subclass.

    Outages: any httpx.TransportError, breaker open, ESPNDataError, a non-JSON 200 body, and HTTP
    401/403/429/5xx. Other 4xx and reader validation errors (ValueError/KeyError) propagate raw.
    """
    from src.core.resilience import CircuitBreakerOpenError
    from src.data.schemas_espn import ESPNDataError

    try:
        return await coro_factory()
    except _TRANSIENT as exc:
        raise _wrap(exc) from exc
    except CircuitBreakerOpenError as exc:
        raise ProviderTransientError("ESPN breaker open") from exc
    except ESPNDataError as exc:
        raise ProviderTransientError("ESPN payload malformed") from exc
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        if code in (401, 403):
            raise ProviderRefused(f"ESPN refused: HTTP {code}") from exc
        if code == 429:
            raise ProviderThrottled("ESPN throttled") from exc
        if code >= 500:
            raise _wrap(exc) from exc
        raise  # other 4xx (e.g. 404 unknown game) stay raw: a fallback provider cannot fix them
    except httpx.TransportError as exc:
        # RemoteProtocolError, ProxyError, UnsupportedProtocol, ...: outage modes not in _TRANSIENT.
        raise _wrap(exc) from exc
    except json.JSONDecodeError as exc:
        # A 200 HTML/maintenance page is an outage, not a bad request. Other ValueError/KeyError
        # (reader validation) still propagate, per the plan 29-02 classification contract.
        raise ProviderTransientError("ESPN payload not JSON") from exc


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

    async def fetch_live_scoreboard(self, sport: str, *, request_context) -> dict:
        reader = _reader(sport)
        await request_context.before_request(0)
        return await _call_live(lambda: reader.get_scoreboard(fresh_only=True))

    async def fetch_game_summary(self, sport: str, game_key: str, *, request_context) -> dict:
        reader = _reader(sport)
        _require(game_key, "game_key")
        await request_context.before_request(0)
        return await _call_live(lambda: reader.get_game_summary(game_key, fresh_only=True))

    async def fetch_live_plays(self, sport: str, game_key: str, limit: int = 50, offset: int = 0, *,
                               request_context) -> dict:
        reader = _reader(sport)
        _require(game_key, "game_key")
        await request_context.before_request(0)
        return await _call_live(lambda: reader.get_plays(game_key, limit, offset, fresh_only=True))

    async def fetch_live_boxscore(self, sport: str, game_key: str, *, request_context) -> dict:
        reader = _reader(sport)
        _require(game_key, "game_key")
        await request_context.before_request(0)
        return await _call_live(lambda: reader.get_boxscore(game_key, fresh_only=True))
