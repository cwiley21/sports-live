"""Negative caches for player and game link misses (Phase 31, ID-02; WR-04).

Players are resolved lazily. A miss (quarantine outcome) is remembered for 15 minutes so a
repeat lookup does not re-run the matcher. Auto outcomes are never cached. Games use their own
cache (match_game_cached) on the read-only request path, so a scoreboard miss is not re-matched
on every request while request writes are off.

The cache is in-process: acceptable under the single-worker assumption (A5). With several
workers each keeps its own copy, which only costs an extra matcher run.
"""
from __future__ import annotations

import threading
import time
from typing import Callable, Hashable

from sqlalchemy.orm import Session

from src.linking import matcher
from src.linking.records import MatchOutcome, ProviderRecord

NEGATIVE_TTL_SECONDS = 900
MAX_ENTRIES = 5000


class NegativeCache:
    def __init__(self, ttl: float = NEGATIVE_TTL_SECONDS, max_entries: int = MAX_ENTRIES,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._ttl = ttl
        self._max = max_entries
        self._clock = clock
        self._lock = threading.Lock()
        self._items: dict[Hashable, float] = {}

    def hit(self, key: Hashable) -> bool:
        with self._lock:
            expires = self._items.get(key)
            if expires is None:
                return False
            if self._clock() >= expires:
                del self._items[key]
                return False
            return True

    def add(self, key: Hashable) -> None:
        with self._lock:
            self._items.pop(key, None)  # re-insert so dict order tracks insertion age
            self._items[key] = self._clock() + self._ttl
            while len(self._items) > self._max:
                del self._items[next(iter(self._items))]

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)


_default_cache = NegativeCache()
_game_cache = NegativeCache()


def clear_all() -> None:
    """Empty the player and game negative caches (tests)."""
    _default_cache.clear()
    _game_cache.clear()


def match_player_cached(db: Session, rec: ProviderRecord, cache: NegativeCache = _default_cache) -> MatchOutcome:
    key = (rec.provider, rec.sport, str(rec.provider_key))
    if cache.hit(key):
        return MatchOutcome(kind="quarantine", internal_key=None, rule="none", candidates=[],
                            reason="negative_cache")
    outcome = matcher.match_player(db, rec)
    if outcome.kind == "quarantine":
        cache.add(key)
    return outcome


def match_game_cached(db: Session, rec: ProviderRecord, cache: NegativeCache = _game_cache) -> MatchOutcome:
    """Read-only game match for the request path. Never writes.

    An auto outcome whose ESPN game is already held by another of this provider's keys (decided
    link) is reported as a miss, the same answer link_record gives under the per-provider partial
    unique index (internal_already_linked), so read-only never serves one ESPN id for two keys.
    """
    key = (rec.provider, rec.sport, str(rec.provider_key))
    if cache.hit(key):
        return MatchOutcome(kind="quarantine", internal_key=None, rule="none", candidates=[],
                            reason="negative_cache")
    outcome = matcher.match_game(db, rec)
    if outcome.kind == "auto" and outcome.internal_key \
            and matcher._occupied_by_other_key(db, rec, outcome.internal_key):
        outcome = MatchOutcome(kind="quarantine", internal_key=None, rule="none", candidates=[],
                               reason="internal_already_linked")
    if outcome.kind == "quarantine":
        cache.add(key)
    return outcome
