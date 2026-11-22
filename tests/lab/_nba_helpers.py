"""NBA fixtures for the Analytics Lab tests (Wave 0 of plan 15.1-02).

`add_nba_game` inserts one ESPN-keyed `games` row and returns its integer primary key (the key that
`nba_team_game.game_id` references). `add_nba_team_game` adds one team's advanced-metrics row.
`seed_nba_league` builds a small deterministic league: 4 teams, 24 completed games (one per day for 24
days, so some teams play back to back) plus 4 unplayed games after them. Rows are flushed, not committed;
call `db.commit()` before a builder that ends its own transaction, or use the builder's own commit.

Tip-offs are naive UTC, exactly like `games.game_date` in production.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Optional

import src.nba_analytics.models  # noqa: F401  (registers nba_team_game on Base.metadata)
from src.models import Game
from src.nba_analytics.models import NbaTeamGame

TEAMS = ("101", "102", "103", "104")
SEASON = 2027
FIRST_TIP = datetime(2026, 11, 2, 0, 0)  # 19:00 Eastern on Nov 1 (EST after the Nov 1 change)
CALC_VERSION = 1


def add_nba_game(db, espn_id: str, season: int, tip_utc_naive: Optional[datetime], home_id: str, away_id: str,
                 home_score: Optional[int] = None, away_score: Optional[int] = None, season_type: int = 2,
                 state: Optional[str] = None, completed: Optional[bool] = None, sport: str = "nba") -> int:
    """Insert one `games` row and return its integer id."""
    if state is None:
        state = "post" if home_score is not None else "pre"
    if completed is None:
        completed = home_score is not None
    row = Game(espn_id=espn_id, sport=sport, season=season, season_type=season_type, game_date=tip_utc_naive,
               home_team_id=home_id, home_team_abbr=f"T{home_id}", away_team_id=away_id,
               away_team_abbr=f"T{away_id}", home_score=home_score, away_score=away_score, state=state,
               completed=completed)
    db.add(row)
    db.flush()
    return int(row.id)


def add_nba_team_game(db, game_pk: int, team_id: str, opp_id: str, is_home: bool, pts: Optional[int],
                      opp_pts: Optional[int], poss: Optional[float], tip_utc_naive: datetime,
                      season: int = SEASON, season_type: int = 2) -> None:
    """Insert one team's `nba_team_game` row (counters other than points are left empty)."""
    db.add(NbaTeamGame(game_id=game_pk, team_id=team_id, opp_team_id=opp_id, season=season,
                       season_type=season_type, game_date=tip_utc_naive, is_home=is_home, pts=pts,
                       opp_pts=opp_pts, poss_game=poss, ot_periods=0, calc_version=CALC_VERSION))
    db.flush()


def seed_nba_league(db) -> SimpleNamespace:
    """4 teams, 24 completed games (one per day) and 4 unplayed games; returns ids by role.

    Day d pairs the teams by rotation so every team meets every other team and some play on consecutive
    days. Scores are deterministic: team 101 is strongest, 104 weakest.
    """
    strength = {"101": 8, "102": 3, "103": -2, "104": -7}
    pairs = [("101", "102"), ("103", "104"), ("101", "103"), ("102", "104"), ("101", "104"), ("102", "103")]
    espn: list[str] = []
    pks: dict[str, int] = {}
    unplayed: list[str] = []
    for d in range(28):
        home, away = pairs[d % 6]
        if (d // 6) % 2:
            home, away = away, home
        tip = FIRST_TIP + timedelta(days=d, hours=1 if d % 3 == 0 else 0)
        eid = f"4{SEASON}{d:03d}"
        if d < 24:
            hs = 108 + strength[home] - strength[away] // 2 + (d % 4)
            as_ = 104 + strength[away] - strength[home] // 2 + ((d + 1) % 3)
            if hs == as_:
                hs += 1
            pks[eid] = add_nba_game(db, eid, SEASON, tip, home, away, hs, as_)
            poss = 98.0 + (d % 5)
            add_nba_team_game(db, pks[eid], home, away, True, hs, as_, poss, tip)
            add_nba_team_game(db, pks[eid], away, home, False, as_, hs, poss, tip)
        else:
            pks[eid] = add_nba_game(db, eid, SEASON, tip, home, away)
            unplayed.append(eid)
        espn.append(eid)
    return SimpleNamespace(espn_ids=espn, pks=pks, unplayed=unplayed,
                           played=[e for e in espn if e not in unplayed], teams=TEAMS)


# ---------------------------------------------------------------------------
# multi-season league for the backtest tests (plan 15.1-04)
# ---------------------------------------------------------------------------

_STRENGTH = {"201": 9, "202": 5, "203": 1, "204": -2, "205": -5, "206": -8, "207": 3, "208": -4}
DAYS_PER_SEASON = 60


def _rounds(teams: list) -> list:
    """Circle-method round robin: each round pairs every team once (len(teams) must be even)."""
    ts = list(teams)
    rounds = []
    for _ in range(len(ts) - 1):
        rounds.append([(ts[i], ts[len(ts) - 1 - i]) for i in range(len(ts) // 2)])
        ts = [ts[0], ts[-1]] + ts[1:-1]
    return rounds


def seed_nba_seasons(db, seasons, teams: int = 6, days: int = DAYS_PER_SEASON) -> SimpleNamespace:
    """Completed regular-season schedules for each season with fixed team strengths and a home edge.

    Every day each team plays once (teams // 2 games per day, a daily tip-off at 00:00 UTC). Scores come from the
    strength gap plus a deterministic pseudo-random swing, so a logistic model can learn but is not perfect.
    Returns ids by season: `by_season[season]` is the list of ESPN ids in tip-off order.
    """
    ids = list(_STRENGTH)[:teams]
    rounds = _rounds(ids)
    by_season: dict = {}
    pks: dict = {}
    tips: dict = {}
    state = 12345
    for season in seasons:
        start = datetime(season - 1, 10, 25, 0, 0)
        by_season[season] = []
        for d in range(days):
            for k, (a, b) in enumerate(rounds[d % len(rounds)]):
                home, away = (a, b) if (d // len(rounds)) % 2 == 0 else (b, a)
                state = (state * 1103515245 + 12345) % (2 ** 31)
                swing = (state >> 8) % 25 - 12
                margin = 2 * (_STRENGTH[home] - _STRENGTH[away]) + 3 + swing
                if margin == 0:
                    margin = 1
                hs = 105 + max(margin, 0) + (state % 3)
                as_ = hs - margin
                eid = f"5{season}{d:03d}{k}"
                tip = start + timedelta(days=d)
                pks[eid] = add_nba_game(db, eid, season, tip, home, away, hs, as_)
                tips[eid] = tip
                poss = 98.0 + (d % 5)
                add_nba_team_game(db, pks[eid], home, away, True, hs, as_, poss, tip, season=season)
                add_nba_team_game(db, pks[eid], away, home, False, as_, hs, poss, tip, season=season)
                by_season[season].append(eid)
    db.commit()
    return SimpleNamespace(by_season=by_season, pks=pks, tips=tips, teams=ids,
                           espn_ids=[e for s in seasons for e in by_season[s]])
