"""Schedule candidates for fallback games: ESPN game ids by team ids, week and kickoff.

Candidates come from Game rows UNION nflverse_games (so a game missing from Game still
matches). Teams are compared by ESPN team id only, never by abbreviation. Read-only.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.linking.keys import espn_key
from src.linking.records import Candidate, ProviderRecord
from src.models import Game, NflverseGame

MAX_CANDIDATES = 3
WINDOW = timedelta(days=1)
_SEASON_TYPES = {2: "REG", 3: "POST", "2": "REG", "3": "POST", "REG": "REG", "POST": "POST"}


def normalise_season_type(value) -> Optional[str]:
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        return _SEASON_TYPES.get(value.strip().upper())
    return _SEASON_TYPES.get(value)


def _naive_utc(value) -> Optional[datetime]:
    """Naive UTC datetime, or None when the value is missing or unparseable (e.g. "TBD")."""
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _cand(espn_id, away_abbr, home_abbr, matched_on=("team", "schedule")) -> Candidate:
    """matched_on is shown to reviewers as evidence, so it must name only what actually matched."""
    return Candidate(
        internal_key=espn_key(espn_id), name=f"{away_abbr} @ {home_abbr}", team=home_abbr,
        position=None, birth_date=None, ids=[{"label": "ESPN ID", "value": str(espn_id)}],
        matched_on=list(matched_on),
    )


def schedule_candidates(db: Session, rec: ProviderRecord, home_espn_id, away_espn_id) -> list[Candidate]:
    extra = rec.extra or {}
    season = extra.get("season")
    stype = normalise_season_type(extra.get("season_type"))
    week = extra.get("week")
    kickoff = _naive_utc(extra.get("kickoff_utc"))
    if season is None or stype is None or week is None or kickoff is None:
        return []
    pair = {str(home_espn_id), str(away_espn_id)}
    found: dict[str, Candidate] = {}

    game_type = 2 if stype == "REG" else 3
    games = db.execute(
        select(Game).where(
            Game.sport == rec.sport, Game.season == season, Game.season_type == game_type,
            Game.week == week, Game.game_date >= kickoff - WINDOW, Game.game_date <= kickoff + WINDOW,
        ).order_by(Game.id)
    ).scalars().all()
    for g in games:
        if g.home_team_id is None or g.away_team_id is None:
            continue
        if {str(g.home_team_id), str(g.away_team_id)} == pair and g.espn_id:
            found.setdefault(str(g.espn_id), _cand(g.espn_id, g.away_team_abbr, g.home_team_abbr))

    if rec.sport == "nfl":
        from src.nflverse.teams import UnknownTeamCode, resolve_team
        dup = {
            e for e, n in db.execute(
                select(NflverseGame.espn, func.count()).where(
                    NflverseGame.season == season, NflverseGame.espn.is_not(None)
                ).group_by(NflverseGame.espn)
            ).all() if n > 1
        }
        rows = db.execute(
            select(NflverseGame).where(
                NflverseGame.season == season, NflverseGame.season_type == stype,
                NflverseGame.week == week, NflverseGame.espn.is_not(None),
            ).order_by(NflverseGame.game_id)
        ).scalars().all()
        for r in rows:
            if r.espn in dup or r.kickoff_utc is None:
                continue
            try:
                ids = {resolve_team(r.home_team, historical=True), resolve_team(r.away_team, historical=True)}
            except UnknownTeamCode:
                continue
            if ids != pair or abs(_naive_utc(r.kickoff_utc) - kickoff) > WINDOW:
                continue
            found.setdefault(str(r.espn), _cand(r.espn, r.away_team, r.home_team))
    # A Game row sharing an ESPN id flagged duplicate in nflverse is not linked either.
        for e in dup:
            found.pop(str(e), None)
    return list(found.values())[:MAX_CANDIDATES]


def _duplicate_espn(db: Session, season) -> set:
    from src.nflverse.duplicates import duplicate_espn_ids
    return duplicate_espn_ids(db, season)


def review_candidates(db: Session, rec: ProviderRecord, home_espn_id=None,
                      away_espn_id=None) -> list[Candidate]:
    """Review-only candidates for a game the strict schedule match could not place (no team link,
    or no schedule match), so a reviewer can confirm instead of only reject. Never auto-links.

    Same sport (and season when known), kickoff within the window, sharing at least one resolved
    ESPN team id (any game in the window when neither team resolved). Closest by shared teams
    then kickoff distance. Duplicate nflverse ESPN ids are left out, as in schedule_candidates."""
    extra = rec.extra or {}
    season = extra.get("season")
    kickoff = _naive_utc(extra.get("kickoff_utc"))
    if kickoff is None:
        return []
    teams = {str(t) for t in (home_espn_id, away_espn_id) if t is not None}
    scored: dict[str, tuple] = {}

    def consider(espn_id, home_id, away_id, when, away_abbr, home_abbr) -> None:
        when = _naive_utc(when)
        if not espn_id or when is None:
            return
        delta = abs(when - kickoff)
        if delta > WINDOW:
            return
        shared = len(teams & {str(home_id), str(away_id)}) if teams else 0
        if teams and not shared:
            return
        key = str(espn_id)
        rank = (-shared, delta)
        # Real evidence only: "team" when a resolved ESPN team id is shared, never "schedule"
        # (the strict team-pair/week match already failed or was never possible).
        evidence = (["team"] if shared else []) + ["kickoff_window"]
        if key not in scored or rank < scored[key][0]:
            scored[key] = (rank, _cand(espn_id, away_abbr, home_abbr, evidence))

    q = select(Game).where(Game.sport == rec.sport, Game.game_date >= kickoff - WINDOW,
                           Game.game_date <= kickoff + WINDOW)
    if season is not None:
        q = q.where(Game.season == season)
    for g in db.execute(q.order_by(Game.id)).scalars().all():
        consider(g.espn_id, g.home_team_id, g.away_team_id, g.game_date, g.away_team_abbr, g.home_team_abbr)

    dup: set = set()
    if rec.sport == "nfl" and season is not None:
        from src.nflverse.teams import UnknownTeamCode, resolve_team
        dup = _duplicate_espn(db, season)
        rows = db.execute(
            select(NflverseGame).where(NflverseGame.season == season, NflverseGame.espn.is_not(None))
            .order_by(NflverseGame.game_id)
        ).scalars().all()
        for r in rows:
            if r.espn in dup:
                continue
            try:
                h, a = resolve_team(r.home_team, historical=True), resolve_team(r.away_team, historical=True)
            except UnknownTeamCode:
                continue
            consider(r.espn, h, a, r.kickoff_utc, r.away_team, r.home_team)
    ordered = sorted(((rank, cand) for key, (rank, cand) in scored.items() if key not in {str(e) for e in dup}),
                     key=lambda item: (item[0], item[1].internal_key))
    return [cand for _, cand in ordered[:MAX_CANDIDATES]]
