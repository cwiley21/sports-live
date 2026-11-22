"""ESPN bio backfill that supplies birth dates for NBA players (job function, never a request path).

Why: 644 of the 1,169 ESPN NBA players have no birth date today, and the Phase 11 exact-profile
linker needs a birth date on BOTH sides (stats.nba.com league endpoints return none), so without
this almost every player would quarantine.

Shape: `backfill_bios(db, fetch_bio, limit)` selects up to `limit` players that still lack a birth
date and have not been tried in the last 30 days, calls the injected `fetch_bio(espn_id)` for each,
and stores `birth_date` plus `bio_fetched_at`. A failed fetch, a 404 or a bio with no birth date
still stamps `bio_fetched_at`, so the same player is not retried every run (and never aborts the
batch). Nothing here commits: the job runner owns the transaction.

Learner note: a database session that sits idle inside a transaction is cut off after 60 seconds,
so the three steps are also exposed separately (`select_bio_targets`, `fetch_bios`, `apply_bios`).
A job can read targets, close that transaction, do the slow network calls with no session open,
then open a fresh session just to write. `backfill_bios` simply runs the three in a row.

`fetch_bio(espn_id)` contract: return the ESPN bio dict (as `parse_athlete_bio` produces), a bare
date, or None when ESPN has no such athlete; it may raise. The real ESPN callable comes from
`default_fetch_bio()`, which tests never invoke against the network.
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Callable, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.ingest.parse_util import parse_birth_date
from src.models import Player

logger = logging.getLogger(__name__)

SPORT = "nba"
BIO_RETRY_AFTER = timedelta(days=30)
DEFAULT_LIMIT = 25
# Stop STARTING new lookups after this much wall clock. One lookup can take the 20 s ESPN timeout,
# so a batch ends within about 140 s: inside the 300 s provider job lease. Players not reached keep
# bio_fetched_at unset and are picked again on the next run.
BATCH_DEADLINE_SECONDS = 120.0
COUNT_KEYS = ("selected", "filled", "not_found", "errors")
_ESPN_ID = re.compile(r"^\d{1,12}$")


@dataclass(frozen=True)
class BioTarget:
    player_id: int
    espn_id: str


@dataclass(frozen=True)
class BioResult:
    player_id: int
    outcome: str  # filled | not_found | error
    birth_date: Optional[date] = None


def select_bio_targets(db: Session, limit: int = DEFAULT_LIMIT,
                       now: Optional[datetime] = None) -> list[BioTarget]:
    """NBA players with no birth date that were never tried, or last tried over 30 days ago.

    Players on a team come first (the ones stats.nba.com can actually return), then the rest.
    """
    now = now or datetime.utcnow()
    cutoff = now - BIO_RETRY_AFTER
    rows = db.execute(
        select(Player.id, Player.espn_id)
        .where(Player.sport == SPORT, Player.birth_date.is_(None),
               (Player.bio_fetched_at.is_(None)) | (Player.bio_fetched_at < cutoff))
        .order_by(Player.current_team_id.is_(None), Player.id)
        .limit(max(int(limit), 0))
    ).all()
    return [BioTarget(player_id=r[0], espn_id=str(r[1])) for r in rows]


def fetch_bios(targets: list[BioTarget], fetch_bio: Callable, *,
               deadline_seconds: float = BATCH_DEADLINE_SECONDS,
               clock: Callable[[], float] = time.monotonic) -> list[BioResult]:
    """Call `fetch_bio` once per target. Touches no database; one failure never aborts the batch.

    Stops starting new lookups once `deadline_seconds` of wall clock have passed (the targets not
    reached are left out, so they stay eligible), and calls `fetch_bio.close()` when it exists so
    the HTTP client the callable owns is always released.
    """
    results: list[BioResult] = []
    started = clock()
    try:
        for target in targets:
            if clock() - started >= deadline_seconds:
                logger.warning("bio batch hit its %.0fs deadline after %d of %d players",
                               deadline_seconds, len(results), len(targets))
                break
            try:
                bio = fetch_bio(target.espn_id)
            except Exception:
                logger.warning("bio fetch failed for nba player %s", target.espn_id, exc_info=True)
                results.append(BioResult(target.player_id, "error"))
                continue
            raw = bio.get("birth_date") if isinstance(bio, dict) else bio
            birth = parse_birth_date(raw)  # stored only after parsing (T-14-20)
            if birth is None or birth.year < 1900 or birth > date.today():
                results.append(BioResult(target.player_id, "not_found"))
            else:
                results.append(BioResult(target.player_id, "filled", birth))
    finally:
        close = getattr(fetch_bio, "close", None)
        if callable(close):
            close()
    return results


def apply_bios(db: Session, results: list[BioResult], now: Optional[datetime] = None) -> dict:
    """Write results: birth date when found, `bio_fetched_at` always. Does not commit."""
    now = now or datetime.utcnow()
    counts = {"selected": len(results), "filled": 0, "not_found": 0, "errors": 0}
    for result in results:
        player = db.get(Player, result.player_id)
        if player is None or player.birth_date is not None:
            continue  # gone, or filled by someone else meanwhile: leave it alone
        player.bio_fetched_at = now
        if result.outcome == "filled":
            player.birth_date = result.birth_date
            counts["filled"] += 1
        elif result.outcome == "error":
            counts["errors"] += 1
        else:
            counts["not_found"] += 1
    db.flush()
    return counts


def backfill_bios(db: Session, fetch_bio: Callable, limit: int = DEFAULT_LIMIT,
                  now: Optional[datetime] = None) -> dict:
    """Select, fetch and apply one batch; returns {selected, filled, not_found, errors}."""
    targets = select_bio_targets(db, limit, now)
    return apply_bios(db, fetch_bios(targets, fetch_bio), now)


def default_fetch_bio(min_interval: float = 0.5, transport=None) -> Callable[[str], Optional[dict]]:
    """Build the real ESPN `fetch_bio(espn_id)` (sync httpx; tests inject `transport` or never call it).

    Uses the same athlete endpoint and the same `parse_athlete_bio` parser as the player page's
    `_lazy_bio` (src/api/players.py), which goes through `refresh_player_bio` in src/ingest/rosters.py.
    Returns the parsed bio dict, or None for a 404. Paced by `min_interval` seconds between calls.
    The returned callable has a `.close()` that releases the HTTP client; `fetch_bios` calls it.
    """
    import httpx

    from src.config.settings import settings
    from src.ingest.espn_client import ATHLETE_BASE, _sport_path
    from src.ingest.rosters import parse_athlete_bio

    client = httpx.Client(timeout=settings.ingest_http_timeout_seconds, follow_redirects=True,
                          transport=transport)
    last_call = [0.0]

    def fetch(espn_id: str) -> Optional[dict]:
        if not _ESPN_ID.match(str(espn_id)):
            raise ValueError("not an ESPN athlete id")
        wait = min_interval - (time.monotonic() - last_call[0])
        if wait > 0:
            time.sleep(wait)
        last_call[0] = time.monotonic()
        resp = client.get(f"{ATHLETE_BASE}/{_sport_path(SPORT)}/athletes/{espn_id}")
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return parse_athlete_bio(resp.json())

    fetch.close = client.close  # type: ignore[attr-defined]
    return fetch
