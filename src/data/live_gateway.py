"""Live gateway: ordered provider chain, in-memory last saved copy, status/score presentation.

Chain with the kill switch ON: fresh ESPN, then any registered fresh fallback (both via
capabilities.execute_capability_tagged), then the last saved copy from either source (freshness
"stale"), then the sport reader's own stale copy (freshness "stale", source "espn"), then
CapabilityUnavailable. With the switch OFF the sport readers are called with default flags and
their bodies are returned untouched (no normalisation, no score guard).

The switch (settings.live_fallback_enabled) is read at call time. Display only: neither
settlement nor ingest routes through this module.

NFL summary and box score are DB-first (db_substitutes.nfl_summary, db_boxscore.nfl_boxscore_state)
before any ESPN call. That branch is free (own data) and is NOT governed by
settings.live_fallback_enabled. Unknown game ids fall through to the chain above unchanged.
"""
from __future__ import annotations

import asyncio
import copy
import importlib
import logging
import threading
from datetime import datetime, timezone
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Optional

import httpx

from src.config.settings import settings
from src.core import live_status
from src.core.resilience import redact_secrets
from src.providers import base, capabilities
from src.providers.base import CapabilityUnavailable

logger = logging.getLogger(__name__)

LAST_GOOD_MAX = 256  # per capability
FRESH = "fresh"
STALE = "stale"
_DEFAULT_SOURCE = "espn"


@dataclass(frozen=True)
class LiveResult:
    body: dict
    source: str
    freshness: str  # "fresh" or "stale"
    unmapped: int = 0  # fallback games/players omitted because they have no ESPN id (Phase 31)


def _translate_commit(session, sport: str, provider: str, capability: str, body: Any,
                      allow_writes: bool, requested_game_id: Optional[str] = None):
    """Translate fallback ids to ESPN ids in one db unit. Returns (body, unmapped, game_unmapped).

    requested_game_id (single-game capabilities) is the ESPN id from the URL: a body that
    translates to any other game counts as unmapped, so game Z is never served under /games/X."""
    from src.linking.translate import UnmappedGame, translate_ids
    game_unmapped = False
    try:
        new_body, unmapped = translate_ids(session, sport, provider, capability, body,
                                           allow_writes=allow_writes,
                                           requested_game_id=requested_game_id)
    except UnmappedGame:
        new_body, unmapped, game_unmapped = None, 1, True
    except Exception as exc:
        # Any other failure (bad payload, database error) must not become a 500: report the body
        # as unmapped so _run takes the saved-copy / reader-stale path. Nothing untranslated leaks.
        _safe_rollback(session)
        logger.warning("id_map translate failed for %s/%s: %s", sport, capability,
                       redact_secrets(type(exc).__name__))
        return None, 1, True
    try:
        # Commits only provider_id_links rows queued for review, and only with writes enabled.
        # Read-only matching adds nothing, but the rollback guarantees a clean session anyway.
        if allow_writes:
            session.commit()
        else:
            session.rollback()
    except Exception as exc:
        _safe_rollback(session)
        logger.warning("id_map translate commit failed for %s/%s: %s", sport, capability,
                       redact_secrets(type(exc).__name__))
        return None, 1, True
    return new_body, unmapped, game_unmapped


def _safe_rollback(session) -> None:
    try:
        session.rollback()
    except Exception as exc:  # a dead connection must not mask the fallback path
        logger.warning("id_map rollback failed: %s", redact_secrets(type(exc).__name__))


# ----------------------------------------------------------------------------- last-good store

# One bounded LRU per capability (key[1]), so paging through plays (one key per limit/offset)
# can never evict the saved scoreboards and summaries the stale tier exists for.
_last_good: "dict[Any, OrderedDict[tuple, tuple[str, dict]]]" = {}
_lock = threading.Lock()


def _partition(key: tuple) -> Any:
    return key[1] if len(key) > 1 else None


def store(key: tuple, source: str, body: dict) -> None:
    saved = copy.deepcopy(body)
    with _lock:
        part = _last_good.setdefault(_partition(key), OrderedDict())
        part[key] = (source, saved)
        part.move_to_end(key)
        while len(part) > LAST_GOOD_MAX:
            part.popitem(last=False)


def get(key: tuple) -> Optional[tuple[str, dict]]:
    with _lock:
        part = _last_good.get(_partition(key))
        entry = part.get(key) if part is not None else None
        if entry is None:
            return None
        part.move_to_end(key)
        return entry[0], copy.deepcopy(entry[1])


def reset_last_good() -> None:
    with _lock:
        _last_good.clear()


def last_good_size() -> int:
    with _lock:
        return sum(len(part) for part in _last_good.values())


# ----------------------------------------------------------------------------- presentation

def _present_game(sport: str, game: Any, status_name: Optional[str] = None) -> str:
    """Normalise one game dict in place; return its internal state."""
    if not isinstance(game, dict):
        return "unknown"
    status = game.get("status")
    raw = status.get("state") if isinstance(status, dict) else None
    state = live_status.normalise_state(raw)
    if isinstance(status, dict):
        status["state"] = state
    if "isLive" in game or isinstance(status, dict):
        game["isLive"] = live_status.is_live(state)
    internal = live_status.internal_state(sport, raw, status_name)
    live_status.score_guard.apply(sport, game.get("id"), game)
    return internal


def _present(sport: str, capability: str, body: Any) -> tuple[Any, str]:
    """Switch-ON only. Return (presented deep copy, internal state of a single-game body or '').

    Body paths touched (confirmed against src/data/{nfl,nba,mlb}.py):
      scoreboard: games[i].status.state, games[i].isLive, games[i].homeTeam/awayTeam.score
                  (scoreboard bodies carry no statusName, so MLB "post" is internally unknown)
      summary:    status.state, isLive (only if present), homeTeam/awayTeam.score, statusName
      plays/boxscore: the same header fields only when present; otherwise passed through.
    """
    if not isinstance(body, dict):
        return body, ""
    out = copy.deepcopy(body)
    internal = ""
    if capability == base.LIVE_SCOREBOARD:
        for game in out.get("games") or []:
            _present_game(sport, game)
    elif capability == base.GAME_SUMMARY:
        internal = _present_game(sport, out, out.get("statusName"))
    else:
        if isinstance(out.get("status"), dict) or isinstance(out.get("homeTeam"), dict) \
                or isinstance(out.get("awayTeam"), dict):
            _present_game(sport, out, out.get("statusName"))
    return out, internal


# ----------------------------------------------------------------------------- gateway

class LiveGateway:
    def __init__(self, sport: str) -> None:
        if sport not in base.SPORTS:
            raise ValueError(f"unknown sport {sport!r}")
        self.sport = sport

    def _reader(self):
        return importlib.import_module(f"src.data.{self.sport}")

    async def _reader_stale(self, capability: str, stale_call) -> Optional[dict]:
        """The sport reader's own saved copy (filled by pollers and settlement reads), no network."""
        try:
            body = await stale_call(self._reader())
        except Exception as exc:  # NoStaleCopyError, or anything else: the original 503 stands
            logger.info("no reader stale copy for %s/%s: %s", self.sport, capability, type(exc).__name__)
            return None
        return body if isinstance(body, dict) else None

    async def _run(self, capability: str, key: tuple, reader_call, tagged_inputs: dict,
                   stale_call=None) -> LiveResult:
        if not settings.live_fallback_enabled:
            body = await reader_call(self._reader())
            stale = isinstance(body, dict) and bool(body.get("is_stale"))
            return LiveResult(body, _DEFAULT_SOURCE, STALE if stale else FRESH)

        store_key = (self.sport, capability) + key
        unmapped = 0
        try:
            source, body = await capabilities.execute_capability_tagged(
                self.sport, capability, reserve_budget=None, skip_unresolvable_budgeted=True,
                **tagged_inputs)
            if source != _DEFAULT_SOURCE:
                # Fallback ids never leave the gateway: translate before present/store.
                # WR-04 owner decision: matching always runs (read-only by default); link and
                # review-queue rows are written only with their own switch on.
                allow_writes = bool(settings.live_fallback_enabled
                                    and settings.id_map_request_writes_enabled)
                requested = str(key[0]) if key and capability != base.LIVE_SCOREBOARD else None
                body, unmapped, game_unmapped = await self._db_call(
                    _translate_commit, self.sport, source, capability, body, allow_writes, requested)
                if game_unmapped:
                    raise CapabilityUnavailable(
                        f"no ESPN id for {self.sport}/{capability} from {source}")
        except (CapabilityUnavailable, base.ProviderTransientError, httpx.TransportError) as exc:
            # Safety net: a transient/transport failure that escaped the chain still gets the saved
            # copy. 4xx HTTPStatusError (e.g. 404 unknown game) is deliberately not caught here.
            logger.warning("live chain exhausted for %s/%s: %s", self.sport, capability,
                           redact_secrets(f"{type(exc).__name__}: {exc}"))
            saved = get(store_key)
            if saved is None and stale_call is not None:
                # Nothing stored by the gateway yet (restart, or a game no one has opened): fall
                # back to the reader's stale tier before giving up. Presented, never stored.
                reader_copy = await self._reader_stale(capability, stale_call)
                if reader_copy is not None:
                    presented, _ = _present(self.sport, capability, reader_copy)
                    return LiveResult(presented, _DEFAULT_SOURCE, STALE)
            if saved is None:
                if isinstance(exc, base.ProviderTransientError):
                    # Not an UPSTREAM_ERRORS type: surface it as the 503 the chain would give.
                    raise CapabilityUnavailable(
                        f"no provider available for {self.sport}/{capability}") from exc
                raise
            return LiveResult(saved[1], saved[0], STALE)

        presented, internal = _present(self.sport, capability, body)
        if internal != "unknown" and isinstance(presented, dict):
            store(store_key, source, presented)
        return LiveResult(presented, source, FRESH, unmapped)

    async def scoreboard(self) -> LiveResult:
        return await self._run(base.LIVE_SCOREBOARD, (), lambda r: r.get_scoreboard(), {},
                               stale_call=lambda r: r.get_scoreboard(stale_only=True))

    async def _db_call(self, fn, *args):
        """Run fn(session, *args) in a thread with a short-lived session closed in finally."""
        from src.core import database

        def _work():
            session = database.SessionLocal()
            try:
                return fn(session, *args)
            finally:
                session.close()

        return await asyncio.to_thread(_work)

    async def summary(self, game_id: str) -> LiveResult:
        if self.sport == "nfl":
            try:
                from src.data import db_substitutes
                body = await self._db_call(db_substitutes.nfl_summary, game_id,
                                           datetime.now(timezone.utc))
                if isinstance(body, dict):
                    return LiveResult(body, "db", FRESH)
            except Exception as exc:
                logger.warning("db nfl summary failed for %s: %s", game_id, type(exc).__name__)
        return await self._run(base.GAME_SUMMARY, (game_id,), lambda r: r.get_game_summary(game_id),
                               {"game_key": game_id},
                               stale_call=lambda r: r.get_game_summary(game_id, stale_only=True))

    async def plays(self, game_id: str, limit: int = 50, offset: int = 0) -> LiveResult:
        return await self._run(
            base.LIVE_PLAYS, (game_id, limit, offset),
            lambda r: r.get_plays(game_id, limit=limit, offset=offset),
            {"game_key": game_id, "limit": limit, "offset": offset},
            stale_call=lambda r: r.get_plays(game_id, limit=limit, offset=offset, stale_only=True))

    async def boxscore(self, game_id: str) -> LiveResult:
        empty = None
        if self.sport == "nfl":
            try:
                from src.data import db_boxscore
                state, body = await self._db_call(db_boxscore.nfl_boxscore_state, game_id,
                                                  datetime.now(timezone.utc))
                if state == "published" and isinstance(body, dict):
                    return LiveResult(body, "nflverse", FRESH)
                if state == "unpublished" and isinstance(body, dict):
                    return LiveResult(body, "nflverse", STALE)
                if state == "pending" and isinstance(body, dict):
                    empty = body
            except Exception as exc:
                logger.warning("db nfl boxscore failed for %s: %s", game_id, type(exc).__name__)
            if empty is not None:
                try:
                    return await self._boxscore_espn(game_id)
                except (CapabilityUnavailable, base.ProviderTransientError, httpx.HTTPError):
                    return LiveResult(empty, "nflverse", STALE)
        return await self._boxscore_espn(game_id)

    async def _boxscore_espn(self, game_id: str) -> LiveResult:
        return await self._run(base.LIVE_BOXSCORE, (game_id,), lambda r: r.get_boxscore(game_id),
                               {"game_key": game_id},
                               stale_call=lambda r: r.get_boxscore(game_id, stale_only=True))


_gateways: dict[str, LiveGateway] = {}


def for_sport(sport: str) -> LiveGateway:
    gw = _gateways.get(sport)
    if gw is None:
        gw = _gateways[sport] = LiveGateway(sport)
    return gw


def apply_provenance(response, live_result: LiveResult) -> None:
    """Set X-Live-Source, X-Live-Freshness and X-Live-Unmapped (server-derived values only)."""
    response.headers["X-Live-Source"] = live_result.source
    response.headers["X-Live-Freshness"] = STALE if live_result.freshness == STALE else FRESH
    response.headers["X-Live-Unmapped"] = str(max(0, int(live_result.unmapped or 0)))
