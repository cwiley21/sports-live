"""Roster + player-status refresh.

Roster JSON only carries injury {status, date}; ``injury_detail`` and ``expected_return`` exist
only in game-summary ``injuries[]``. So detail/return are filled only for teams with a game in
state 'pre' starting soon (48h in the 6h sweep, ``window`` in the pre-game refresh). Players on
teams with no upcoming game keep roster-only status (injury_status, no detail/return); the
post-final ``ingest_game`` refreshes them again.

Standalone: ``uv run python -m src.ingest.rosters --sport nfl``
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable, Optional

from sqlalchemy.orm import Session

from src.ingest.sports import get_parser
from src.ingest.parse_util import fold_name, parse_birth_date
from src.models import Game, Player, PlayerStatus

logger = logging.getLogger(__name__)


@dataclass
class SweepResult:
    players_upserted: int = 0
    statuses: int = 0
    teams_ok: int = 0
    teams_failed: int = 0
    freed: int = 0


async def refresh_team_roster(db: Session, client, sport: str, team_id: str, team_abbr: str) -> tuple[set[str], int]:
    """Upsert players + one PlayerStatus row each for a team. Commits. Returns (seen espn ids, upserted)."""
    parser = get_parser(sport)
    entries = parser.parse_roster(await client.get_roster(sport, team_id), team_id, team_abbr)
    seen: set[str] = set()
    upserted = 0
    now = datetime.utcnow()
    for e in entries:
        seen.add(e.espn_player_id)
        p = db.query(Player).filter(Player.espn_id == e.espn_player_id, Player.sport == sport).one_or_none()
        if p is None:
            if e.on_practice_squad:
                continue  # never create Player rows for practice-squad entries
            p = Player(espn_id=e.espn_player_id, sport=sport)
            db.add(p)
        for k, v in dict(first_name=e.first_name, last_name=e.last_name, jersey=e.jersey,
                         position_abbr=e.position_abbr, position_name=e.position_name,
                         headshot_url=e.headshot_url, experience_years=e.experience_years).items():
            if v is not None:
                setattr(p, k, v)
        if p.birth_date is None and e.birth_date is not None:
            p.birth_date = e.birth_date  # fill only; never overwrite an existing value
        if e.name:
            p.name = e.name
            p.search_name = fold_name(e.name)
        p.current_team_id = e.team_id
        p.current_team_abbr = e.team_abbr
        p.updated_at = now
        db.flush()
        st = db.get(PlayerStatus, p.id)
        if st is None:
            st = PlayerStatus(player_id=p.id)
            db.add(st)
        st.injury_status = e.injury_status
        if not (e.on_practice_squad and e.roster_status == "free_agent"):
            st.roster_status = e.roster_status
        st.updated_at = now
        upserted += 1
    db.commit()
    return seen, upserted


BIO_MAX_AGE = timedelta(days=30)
BIO_PER_TEAM_CAP = 50


def _num(v) -> Optional[float]:
    try:
        return float(v) if v is not None and v != "" else None
    except (TypeError, ValueError):
        return None


def _int(v) -> Optional[int]:
    n = _num(v)
    return int(n) if n is not None else None


def parse_athlete_bio(payload) -> dict:
    """Pure parser for the ESPN athlete payload. Never raises; missing fields are None."""
    out = dict(birth_date=None, height_in=None, weight_lb=None, college=None, birth_place=None,
               draft_year=None, draft_round=None, draft_pick=None, experience_years=None)
    try:
        a = payload.get("athlete", payload) if isinstance(payload, dict) else {}
        if not isinstance(a, dict):
            return out
        out["birth_date"] = parse_birth_date(a.get("dateOfBirth")) or parse_birth_date(a.get("displayDOB"))
        out["height_in"] = _num(a.get("height"))
        out["weight_lb"] = _num(a.get("weight"))
        col = a.get("college")
        if isinstance(col, dict):
            out["college"] = col.get("name") or col.get("shortName")
        elif isinstance(col, str):
            out["college"] = col
        bp = a.get("birthPlace")
        if isinstance(bp, dict):
            parts = [bp.get("city"), bp.get("state") or bp.get("country")]
            out["birth_place"] = ", ".join(str(x) for x in parts if x) or None
        dr = a.get("draft")
        if isinstance(dr, dict):
            out["draft_year"] = _int(dr.get("year"))
            out["draft_round"] = _int(dr.get("round"))
            out["draft_pick"] = _int(dr.get("selection"))
        ex = a.get("experience")
        if isinstance(ex, dict):
            out["experience_years"] = _int(ex.get("years"))
    except Exception:  # defensive: parser must never raise
        logger.debug("athlete bio parse failed", exc_info=True)
    return out


async def refresh_player_bio(db: Session, client, player: Player) -> bool:
    """Fetch + apply bio for one player. Returns True on success; errors are logged, not raised."""
    try:
        payload = await client.get_athlete(player.sport, player.espn_id)
        bio = parse_athlete_bio(payload)
        for k, v in bio.items():
            if v is not None:
                setattr(player, k, v)
        player.bio_fetched_at = datetime.utcnow()
        db.commit()
        return True
    except Exception:
        db.rollback()
        logger.warning("bio refresh failed for %s %s", player.sport, player.espn_id, exc_info=True)
        return False


async def refresh_stale_bios(db: Session, client, sport: str, team_id: str,
                             cap: int = BIO_PER_TEAM_CAP) -> int:
    """Refresh bios for a team's players never fetched or older than 30 days (capped)."""
    if not hasattr(client, "get_athlete"):
        return 0
    cutoff = datetime.utcnow() - BIO_MAX_AGE
    players = (
        db.query(Player)
        .filter(Player.sport == sport, Player.current_team_id == str(team_id))
        .filter((Player.bio_fetched_at.is_(None)) | (Player.bio_fetched_at < cutoff))
        .limit(cap)
        .all()
    )
    # Snapshot plain values and end the read transaction before the network await: the engine
    # sets idle_in_transaction_session_timeout, which kills a session held open across fetches.
    rows = [(p.id, p.sport, p.espn_id) for p in players]
    db.rollback()
    ok = 0
    # gather under the client's shared rate limiter; DB writes are applied on this one session
    fetched = await asyncio.gather(
        *(client.get_athlete(psport, eid) for _, psport, eid in rows), return_exceptions=True
    )
    now = datetime.utcnow()
    for (pid, psport, eid), payload in zip(rows, fetched):
        if isinstance(payload, BaseException):
            logger.warning("bio fetch failed for %s %s: %s", psport, eid, payload)
            continue
        p = db.get(Player, pid)
        if p is None:
            continue
        for k, v in parse_athlete_bio(payload).items():
            if v is not None:
                setattr(p, k, v)
        p.bio_fetched_at = now
        ok += 1
    db.commit()
    return ok


def _apply_summary_injuries(db: Session, parser, summary: dict, sport: str) -> None:
    for inj in parser.parse_summary_injuries(summary):
        p = db.query(Player).filter(Player.espn_id == inj["athlete_id"], Player.sport == sport).one_or_none()
        if p is None:
            continue
        st = db.get(PlayerStatus, p.id)
        if st is None:
            st = PlayerStatus(player_id=p.id)
            db.add(st)
        if inj.get("detail"):
            st.injury_detail = inj["detail"]
        if inj.get("return_date"):
            st.expected_return = inj["return_date"]
        st.updated_at = datetime.utcnow()
    db.commit()


async def _refresh_injury_details(db_factory, client, games: list[tuple[str, str]]) -> None:
    """One summary per (sport, espn_id); errors logged."""
    for sport, eid in dict.fromkeys(games):
        db = db_factory()
        try:
            summary = await client.get_summary(sport, eid)
            _apply_summary_injuries(db, get_parser(sport), summary, sport)
        except Exception:
            db.rollback()
            logger.warning("injury detail refresh failed for %s %s", sport, eid, exc_info=True)
        finally:
            db.close()


def _upcoming(db_factory, now: datetime, window: timedelta, sport: Optional[str] = None) -> list[Game]:
    db = db_factory()
    try:
        q = db.query(Game).filter(Game.state == "pre", Game.game_date >= now - timedelta(minutes=30),
                                  Game.game_date <= now + window)
        if sport:
            q = q.filter(Game.sport == sport)
        games = q.all()
        db.expunge_all()
        return games
    finally:
        db.close()


async def refresh_all_rosters(db_factory: Callable[[], Session], client, sport: str,
                              now: Optional[datetime] = None, bios: bool = True) -> SweepResult:
    """Refresh every team; then mark players absent from all successfully fetched rosters free_agent.

    ``bios=False`` skips the per-player athlete fetches (the slow part: ~1 req/player at the ingest
    rate limit), leaving a roster/status-only sweep of ~1 request per team.
    """
    now = now or datetime.utcnow()
    res = SweepResult()
    fetched_ok: set[str] = set()
    seen: set[str] = set()
    teams = await client.list_teams(sport)
    for i, t in enumerate(teams, 1):
        db = db_factory()
        try:
            ids, n = await refresh_team_roster(db, client, sport, t["id"], t.get("abbreviation"))
            b = 0
            if bios:
                try:
                    b = await refresh_stale_bios(db, client, sport, t["id"])
                except Exception:
                    db.rollback()
                    logger.warning("bio sweep failed for %s team %s", sport, t.get("id"), exc_info=True)
            fetched_ok.add(str(t["id"]))
            seen |= ids
            res.players_upserted += n
            res.statuses += n
            res.teams_ok += 1
            logger.info("[%d/%d] %s %s: %d players, %d bios", i, len(teams), sport,
                        t.get("abbreviation") or t.get("id"), n, b)
        except Exception:
            db.rollback()
            res.teams_failed += 1
            logger.warning("[%d/%d] roster refresh failed for %s team %s", i, len(teams), sport,
                           t.get("id"), exc_info=True)
        finally:
            db.close()

    if fetched_ok:
        db = db_factory()
        try:
            for p in db.query(Player).filter(Player.sport == sport, Player.current_team_id.in_(fetched_ok)).all():
                if p.espn_id in seen:
                    continue
                p.current_team_id = None
                p.current_team_abbr = None
                st = db.get(PlayerStatus, p.id)
                if st is None:
                    st = PlayerStatus(player_id=p.id)
                    db.add(st)
                st.roster_status = "free_agent"
                st.updated_at = datetime.utcnow()
                res.freed += 1
            db.commit()
        except Exception:
            db.rollback()
            logger.warning("free-agent pass failed for %s", sport, exc_info=True)
        finally:
            db.close()

    games = _upcoming(db_factory, now, timedelta(hours=48), sport)
    await _refresh_injury_details(db_factory, client, [(g.sport, g.espn_id) for g in games])
    return res


async def refresh_rosters_for_upcoming_games(db_factory: Callable[[], Session], client, now: Optional[datetime] = None,
                                             window: timedelta = timedelta(hours=2)) -> int:
    """Refresh both teams (deduped) of 'pre' games starting within ``window``, plus injury detail."""
    now = now or datetime.utcnow()
    games = _upcoming(db_factory, now, window)
    teams: dict[tuple[str, str], Optional[str]] = {}
    for g in games:
        for tid, abbr in ((g.home_team_id, g.home_team_abbr), (g.away_team_id, g.away_team_abbr)):
            if tid:
                teams.setdefault((g.sport, str(tid)), abbr)
    done = 0
    for (sport, tid), abbr in teams.items():
        db = db_factory()
        try:
            await refresh_team_roster(db, client, sport, tid, abbr)
            done += 1
        except Exception:
            db.rollback()
            logger.warning("upcoming roster refresh failed for %s team %s", sport, tid, exc_info=True)
        finally:
            db.close()
    await _refresh_injury_details(db_factory, client, [(g.sport, g.espn_id) for g in games])
    return done


def main(argv=None) -> int:
    from sqlalchemy.orm import sessionmaker

    from src.config import settings
    from src.core.db_engine import create_db_engine
    from src.core.migrations import SchemaNotAtHead, assert_schema_at_head
    from src.ingest.espn_client import EspnIngestClient

    ap = argparse.ArgumentParser(description="Run one roster refresh sweep")
    ap.add_argument("--sport", required=True, choices=["nfl", "nba", "mlb"])
    ap.add_argument("--db-url", default=getattr(settings, "database_url", None), help="PostgreSQL URL")
    ap.add_argument("--no-bios", action="store_true",
                    help="skip per-player bio fetches (roster/status only, ~1 request per team)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        engine = create_db_engine(args.db_url)
    except ValueError:
        print("ERROR: --db-url must be a PostgreSQL URL.", file=sys.stderr)
        return 2
    try:
        assert_schema_at_head(engine)
    except SchemaNotAtHead as exc:
        engine.dispose()
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    factory = sessionmaker(bind=engine)
    if not args.no_bios:
        print("Fetching rosters + player bios at the ingest rate limit; this takes ~10 min (nba) "
              "to ~30 min (nfl). Use --no-bios for a quick roster-only sweep.", flush=True)

    async def _run():
        async with EspnIngestClient() as client:
            return await refresh_all_rosters(factory, client, args.sport, bios=not args.no_bios)

    try:
        r = asyncio.run(_run())
    finally:
        engine.dispose()
    print(f"players upserted={r.players_upserted} statuses={r.statuses} "
          f"teams ok={r.teams_ok} teams failed={r.teams_failed} freed={r.freed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
