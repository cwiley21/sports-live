"""Pure readers over our own tables (nflverse_games, game_odds, static venue and team tables).

No network. Never imported by settlement or by nfl.get_game_summary / nfl.get_boxscore: per the phase 30
decision, settlement must not see DB substitutes. Every reader takes a SQLAlchemy Session (except
nfl_venue_name) and uses ORM selects with bound values only.

Ordering rule: games are compared by (season, week), never by kickoff_utc against gameday (timestamptz versus
naive mismatch). A "final" is a row with both scores present, matching src/api/nfl_schedule.py.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from src.lab.venues import get_venue
from src.models import GameOdds, NflverseGame
from src.nflverse.teams import NFL_TEAM_ESPN_ID, TEAM_INFO, canonical_abbr

# Every nflverse code a team has used, including pre-relocation codes (SD 2016, OAK 2016-2019,
# STL 2015) so form/last-five windows that cross a relocation still find the team's games.
_VARIANTS = {"LAR": ("LAR", "LA", "STL"), "WSH": ("WSH", "WAS"), "LAC": ("LAC", "SD"),
             "LV": ("LV", "OAK")}


def _codes(team_code: str) -> list[str]:
    """All nflverse code variants for one team (LA/LAR/STL, WAS/WSH, SD/LAC, OAK/LV)."""
    norm = canonical_abbr(team_code)
    return list(_VARIANTS.get(norm, (norm,)))


def _iso_utc(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def read_game_odds(db: Session, game_id: str, sport: str) -> Optional[dict]:
    """The last stored odds row for a game as a plain dict, or None. fetched_at is an ISO string with +00:00."""
    row = db.execute(
        select(GameOdds).where(GameOdds.game_id == str(game_id), GameOdds.sport == sport)
    ).scalars().first()
    if row is None:
        return None
    return {
        "game_id": row.game_id,
        "sport": row.sport,
        "home_ml_odds": row.home_ml_odds,
        "away_ml_odds": row.away_ml_odds,
        "home_ml_prob": row.home_ml_prob,
        "away_ml_prob": row.away_ml_prob,
        "spread": row.spread,
        "spread_odds": row.spread_odds,
        "spread_away_odds": row.spread_away_odds,
        "total": row.total,
        "over_odds": row.over_odds,
        "under_odds": row.under_odds,
        "source": row.source,
        "fetched_at": _iso_utc(row.fetched_at),
    }


def get_nfl_game(db: Session, espn_id: str) -> Optional[NflverseGame]:
    return db.execute(
        select(NflverseGame).where(NflverseGame.espn == str(espn_id))
    ).scalars().first()


def _team_clause(codes: list[str]):
    return or_(NflverseGame.home_team.in_(codes), NflverseGame.away_team.in_(codes))


def _before_clause(game: NflverseGame):
    return or_(
        NflverseGame.season < game.season,
        and_(NflverseGame.season == game.season, NflverseGame.week < game.week),
    )


def _final_clause():
    return and_(
        NflverseGame.week.is_not(None),
        NflverseGame.home_score.is_not(None),
        NflverseGame.away_score.is_not(None),
    )


def _entry(g: NflverseGame, codes: list[str]) -> dict:
    is_home = g.home_team in codes
    mine, theirs = (g.home_score, g.away_score) if is_home else (g.away_score, g.home_score)
    opp = g.away_team if is_home else g.home_team
    result = "W" if mine > theirs else "L" if mine < theirs else "T"
    return {
        "result": result,
        "score": f"{mine}-{theirs}",
        "atVs": "vs" if is_home else "@",
        "opponent": canonical_abbr(opp),
    }


def nfl_last_five(db: Session, game: NflverseGame, team_code: str) -> list[dict]:
    """Up to 5 finals strictly before `game` by (season, week), newest first."""
    if game.week is None:
        return []
    codes = _codes(team_code)
    rows = db.execute(
        select(NflverseGame)
        .where(_team_clause(codes), _final_clause(), _before_clause(game), NflverseGame.game_id != game.game_id)
        .order_by(NflverseGame.season.desc(), NflverseGame.week.desc())
        .limit(5)
    ).scalars().all()
    return [_entry(g, codes) for g in rows]


def nfl_record(db: Session, game: NflverseGame, team_code: str) -> str:
    """"W-L" or "W-L-T" from REG finals of the game's season before the game's week."""
    if game.week is None:
        return "0-0"
    codes = _codes(team_code)
    rows = db.execute(
        select(NflverseGame).where(
            _team_clause(codes),
            _final_clause(),
            NflverseGame.season == game.season,
            NflverseGame.season_type == "REG",
            NflverseGame.week < game.week,
            NflverseGame.game_id != game.game_id,
        )
    ).scalars().all()
    wins = losses = ties = 0
    for g in rows:
        r = _entry(g, codes)["result"]
        if r == "W":
            wins += 1
        elif r == "L":
            losses += 1
        else:
            ties += 1
    return f"{wins}-{losses}-{ties}" if ties else f"{wins}-{losses}"


def nfl_venue_name(game: NflverseGame) -> Optional[str]:
    venue = get_venue(getattr(game, "stadium_id", None))
    return venue.name if venue else None


def _empty_form() -> dict:
    return {
        "last5": "N/A",
        "avg_pts_for": None,
        "avg_pts_against": None,
        "differential": None,
        "streak": "N/A",
        "last_updated": None,
    }


def nfl_team_form(db: Session, team_abbr: str, limit: int = 5) -> dict:
    """Same shape as features.fetch_team_form, over the team's latest finals."""
    codes = _codes(team_abbr)
    rows = db.execute(
        select(NflverseGame)
        .where(_team_clause(codes), _final_clause())
        .order_by(NflverseGame.season.desc(), NflverseGame.week.desc())
        .limit(limit)
    ).scalars().all()
    if not rows:
        return _empty_form()
    games = []
    for g in rows:
        is_home = g.home_team in codes
        pf, pa = (g.home_score, g.away_score) if is_home else (g.away_score, g.home_score)
        games.append({"res": "W" if pf > pa else "L" if pf < pa else "T", "pf": pf, "pa": pa})
    wins = sum(1 for g in games if g["res"] == "W")
    losses = sum(1 for g in games if g["res"] == "L")
    ties = len(games) - wins - losses
    avg_for = sum(g["pf"] for g in games) / len(games)
    avg_against = sum(g["pa"] for g in games) / len(games)
    # A tie ends a W/L streak; a run of ties from the latest game is reported as T<n>.
    streak = 0
    for g in games:
        if g["res"] == games[0]["res"]:
            streak += 1
        else:
            break
    return {
        "last5": f"{wins}-{losses}-{ties}" if ties else f"{wins}-{losses}",
        "avg_pts_for": round(avg_for, 1),
        "avg_pts_against": round(avg_against, 1),
        "differential": round(avg_for - avg_against, 1),
        "streak": f"{games[0]['res']}{streak}",
        "last_updated": datetime.now(timezone.utc).isoformat(),
        "is_stale": False,
    }


def _team_obj(db: Session, game: NflverseGame, code: str, home_away: str, score: Optional[int]) -> dict:
    abbr = canonical_abbr(code)
    espn_id = NFL_TEAM_ESPN_ID.get(abbr)
    info = TEAM_INFO.get(str(espn_id)) if espn_id is not None else None
    name = info["name"] if info else abbr
    return {
        "id": str(info["id"]) if info else None,
        "name": name,
        "abbreviation": info["abbr"] if info else abbr,
        "displayName": name,
        "logo": info.get("logo") if info else None,
        "logoDark": info.get("logo_dark") if info else None,
        "color": info.get("color") if info else None,
        "alternateColor": info.get("alternate_color") if info else None,
        "homeAway": home_away,
        "record": nfl_record(db, game, code),
        "score": int(score) if score is not None else 0,
        "linescores": None,
    }


def _odds_line(row: Optional[dict], home_abbr: str) -> Optional[dict]:
    if row is None:
        return None
    spread = row["spread"]
    if spread is None:
        details = None
    elif spread == 0:
        details = "EVEN"
    else:
        sign = "-" if spread < 0 else "+"
        mag = abs(spread)
        text = str(int(mag)) if float(mag).is_integer() else f"{mag:g}"
        details = f"{home_abbr} {sign}{text}"
    return {"details": details, "overUnder": row["total"], "spread": spread, "provider": row["source"]}


def nfl_summary(db: Session, espn_id: str, now: datetime) -> Optional[dict]:
    """A GameDetail-shaped dict for an NFL game built only from our DB, or None if unknown."""
    game = get_nfl_game(db, espn_id)
    if game is None or not game.home_team or not game.away_team:
        return None
    final = game.home_score is not None and game.away_score is not None
    home = _team_obj(db, game, game.home_team, "home", game.home_score)
    away = _team_obj(db, game, game.away_team, "away", game.away_score)
    if final:
        status = {"state": "post", "detail": "Final", "description": "Final", "period": 4, "clock": "0:00"}
    else:
        kick = game.kickoff_utc
        if kick is not None and kick.tzinfo is None:
            kick = kick.replace(tzinfo=timezone.utc)
        n = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
        detail = "Kickoff passed, final score pending" if kick is not None and n > kick else "Scheduled"
        status = {"state": "pre", "detail": detail, "description": "Scheduled", "period": 0, "clock": "0:00"}
    start = _iso_utc(game.kickoff_utc) or (game.gameday.isoformat() if game.gameday else None)
    home_abbr, away_abbr = home["abbreviation"], away["abbreviation"]
    odds_row = read_game_odds(db, str(espn_id), "nfl")
    return {
        "id": str(espn_id),
        "name": f"{away['name']} at {home['name']}",
        "shortName": f"{away_abbr} @ {home_abbr}",
        "startTime": start,
        "homeTeam": home,
        "awayTeam": away,
        "status": status,
        "drives": [],
        "leaders": [],
        "scoringPlays": [],
        "lastUpdated": _iso_utc(now if now.tzinfo else now.replace(tzinfo=timezone.utc)),
        "odds": _odds_line(odds_row, home_abbr),
        "injuries": None,
        "lastFive": {
            "home": nfl_last_five(db, game, game.home_team),
            "away": nfl_last_five(db, game, game.away_team),
        },
        "seasonSeries": None,
        "teamStats": None,
        "venue": nfl_venue_name(game),
        "seasonType": 3 if game.season_type == "POST" else 2,
    }


def is_final_summary(body: dict) -> bool:
    return bool(body) and (body.get("status") or {}).get("state") == "post"


def nfl_placement_game(db: Session, espn_id: str, now: datetime) -> Optional[dict]:
    """GameDetail-shaped dict for bet placement, or None when the DB cannot answer authoritatively.

    Used only by the placement and odds-refresh paths in main.py; never imported by
    src/settlement or src/data/nfl.py (settlement stays on ESPN). Returns None for an
    unknown game or a null kickoff_utc so the caller asks ESPN and the kickoff lock is
    never skipped by guessing from the naive gameday date. The reader never decides the
    lock itself: a kickoff in the past is still returned and the caller rejects it.
    """
    game = get_nfl_game(db, espn_id)
    if game is None or game.kickoff_utc is None:
        return None
    return nfl_summary(db, espn_id, now)
