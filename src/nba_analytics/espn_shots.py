"""ESPN play-by-play shots into nba_shot (no stats.nba.com needed).

Mapping (see .planning/quick/261212-07x-*/FEASIBILITY.md): ESPN x/y are feet with the basket at
(25, 0); nba_shot wants tenths of feet with the basket at the origin. Rows are keyed
nba_player_id='espn:<athlete id>' and game_id='espn:<event id>'; the shot read path falls back to
that key when a player has no stats.nba.com link. Gated by settings.nba_espn_shots_enabled (off).

New games: src/ingest/ingest.py calls persist_game_shots after each NBA box score is stored, using the
summary it already downloaded (no extra request). Games stored before the switch was turned on:

  python -m src.nba_analytics.espn_shots --season 2027 [--limit 5]

The backfill skips games that already have shots, so it can be stopped and run again.

Zones are computed here from the location and the 2PT/3PT flag. Against 400 captured stats.nba.com
shots the rules reproduce every official zone; ESPN rounds to whole feet, so about 4% of its shots
land in the neighbouring zone (392 shots compared, left and right agree on all of them).
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import math
import sys
from datetime import datetime
from typing import Optional

from sqlalchemy import Integer, case, cast, func, select

from src.nba_analytics import teams
from src.nba_analytics.models import NbaShot
from src.nba_analytics.stats_writers import write_league_zones, write_shots

logger = logging.getLogger(__name__)

KEY_PREFIX = "espn:"
SEASON_TYPES = {2: "REG", 3: "PST"}   # preseason and play-in shots are not stored

BASKET_X_FT = 25
SENTINEL_LIMIT = 1000   # ESPN uses about -2.1e8 for "no coordinate"


def espn_to_loc(x, y) -> Optional[tuple]:
    """(loc_x, loc_y) in tenths of feet, basket at the origin, or None for missing/sentinel values."""
    try:
        fx, fy = float(x), float(y)
    except (TypeError, ValueError):
        return None
    if abs(fx) > SENTINEL_LIMIT or abs(fy) > SENTINEL_LIMIT:
        return None
    return int(round((fx - BASKET_X_FT) * 10)), int(round(fy * 10))


def zone_basic(loc_x: int, loc_y: int, three: bool) -> str:
    """Official zone name for a shot in tenths of feet (the baseline is 5.25 ft behind the basket)."""
    if loc_y > 417.5:                       # past half court (47 ft from the baseline)
        return "Backcourt"
    if three:
        if loc_y <= 87.5:                   # the straight part of the line ends 14 ft from the baseline
            return "Left Corner 3" if loc_x < 0 else "Right Corner 3"
        return "Above the Break 3"
    if math.hypot(loc_x, loc_y) <= 40:
        return "Restricted Area"
    if abs(loc_x) <= 80 and loc_y <= 137.5:  # 16 ft lane, free throw line 19 ft from the baseline
        return "In The Paint (Non-RA)"
    return "Mid-Range"


def _team(espn_team_id) -> Optional[str]:
    try:
        return teams.espn_to_nba(str(espn_team_id))
    except Exception:  # unmapped team: keep the shot, drop the team id
        return None


def parse_espn_shots(summary: dict) -> list:
    """Shot dicts (kind='shot') for write_shots from an ESPN summary payload."""
    event = str((summary.get("header") or {}).get("id") or "")
    out = []
    for p in summary.get("plays") or []:
        if not p.get("shootingPlay") or "free throw" in str((p.get("type") or {}).get("text", "")).lower():
            continue
        coord = p.get("coordinate") or {}
        loc = espn_to_loc(coord.get("x"), coord.get("y"))
        parts = p.get("participants") or []
        shooter = ((parts[0] if parts else {}).get("athlete") or {}).get("id")
        if loc is None or shooter is None or not event or p.get("sequenceNumber") is None:
            continue
        pts = p.get("pointsAttempted")
        out.append({
            "kind": "shot", "game_id": f"espn:{event}", "game_event_id": int(p["sequenceNumber"]),
            "nba_player_id": f"espn:{shooter}", "nba_team_id": _team((p.get("team") or {}).get("id")),
            "loc_x": loc[0], "loc_y": loc[1], "made": bool(p.get("scoringPlay")),
            "shot_type": "3PT" if pts == 3 else "2PT",
            "zone_basic": zone_basic(*loc, pts == 3), "zone_area": None,
            "zone_range": None, "distance_ft": round(math.hypot(*loc) / 10, 1),
        })
    return out


def ingest_espn_game_shots(db, summary: dict, settings, now) -> dict:
    """Write one game's shots when enabled; {'skipped': 'disabled'} (and no DB access) otherwise."""
    if not getattr(settings, "nba_espn_shots_enabled", False):
        return {"skipped": "disabled"}
    header = summary.get("header") or {}
    season = header.get("season") or {}
    season_type = SEASON_TYPES.get(season.get("type"))
    if season_type is None:
        return {"skipped": "season_type"}
    return write_shots(db, parse_espn_shots(summary), int(season["year"]), season_type, now)


def refresh_league_zones(db, label: int, season_type: str, now: datetime) -> dict:
    """Rebuild the league FG% per zone from the stored ESPN shots. Caller commits.

    Does nothing when stats.nba.com shots exist for the season: that feed brings its own totals.
    """
    st = next(k for k, v in SEASON_TYPES.items() if v == season_type)
    where = (NbaShot.season == label, NbaShot.season_type == st)
    if db.execute(select(NbaShot.season).where(
            *where, ~NbaShot.nba_player_id.startswith(KEY_PREFIX)).limit(1)).first():
        return {"skipped": "nba_stats"}
    rows = db.execute(
        select(NbaShot.zone_basic, func.count(), cast(func.sum(case((NbaShot.made.is_(True), 1), else_=0)), Integer))
        .where(*where, NbaShot.zone_basic.is_not(None)).group_by(NbaShot.zone_basic)).all()
    return write_league_zones(db, [
        {"kind": "shot_league_zone", "zone_basic": z, "fga": fga, "fgm": fgm, "fg_pct": fgm / fga}
        for z, fga, fgm in rows], label, season_type, now)


def persist_game_shots(db, summary: dict, settings, now: datetime) -> None:
    """Store one finished game's shots and refresh the league zones. Never raises: the box score,
    already committed by the caller, must not depend on shots."""
    if not getattr(settings, "nba_espn_shots_enabled", False):
        return
    try:
        if ingest_espn_game_shots(db, summary, settings, now).get("inserted"):
            season = summary["header"]["season"]
            refresh_league_zones(db, int(season["year"]), SEASON_TYPES[season["type"]], now)
        db.commit()
    except Exception:
        db.rollback()
        logger.warning("NBA shot ingest failed", exc_info=True)


# ------------------------------------------------------------------ backfill

def games_without_shots(db, label: int) -> list[str]:
    """ESPN ids of the season's stored final games that have no ESPN shots yet, newest first."""
    from src.models import Game
    have = select(NbaShot.game_id).where(NbaShot.season == label, NbaShot.game_id.startswith(KEY_PREFIX))
    return list(db.execute(
        select(Game.espn_id).where(
            Game.sport == "nba", Game.season == label, Game.box_ingested_at.is_not(None),
            Game.season_type.in_(SEASON_TYPES), (KEY_PREFIX + Game.espn_id).not_in(have))
        .order_by(Game.game_date.desc())).scalars())


async def backfill(session_factory, client, label: int, settings, limit: Optional[int] = None,
                   progress=print) -> dict:
    """Fetch and store shots game by game (one commit each), then refresh the league zones once."""
    out = {"games": 0, "shots": 0, "empty": 0, "failed": 0}
    with session_factory() as db:
        ids = games_without_shots(db, label)[:limit]
    progress(f"{len(ids)} game(s) to fetch")
    for i, eid in enumerate(ids, 1):
        try:
            summary = await client.get_summary("nba", eid)
            with session_factory() as db:
                n = ingest_espn_game_shots(db, summary, settings, datetime.utcnow()).get("inserted", 0)
                db.commit()
            out["games"] += 1
            out["shots"] += n
            out["empty"] += n == 0
        except Exception as exc:
            out["failed"] += 1
            progress(f"  {eid} failed: {exc}")
        if i % 25 == 0:
            progress(f"  {i}/{len(ids)}")
    with session_factory() as db:
        for season_type in SEASON_TYPES.values():
            refresh_league_zones(db, label, season_type, datetime.utcnow())
        db.commit()
    progress(" ".join(f"{k}={v}" for k, v in out.items()))
    return out


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m src.nba_analytics.espn_shots",
                                description="Backfill NBA shots from ESPN for games already stored.")
    p.add_argument("--season", type=int, required=True, help="season end year (2027 = 2026-27)")
    p.add_argument("--limit", type=int, help="stop after N games (smoke run)")
    args = p.parse_args(argv)
    from src.config.settings import settings
    if not settings.nba_espn_shots_enabled:
        print("NBA_ESPN_SHOTS_ENABLED is false: nothing to do")
        return 2
    from src.core.database import SessionLocal
    from src.ingest.espn_client import EspnIngestClient

    async def _run():
        async with EspnIngestClient() as client:
            return await backfill(SessionLocal, client, args.season, settings, args.limit)
    return 1 if asyncio.run(_run())["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
