"""Deterministic 4-team mini league for Phase 15 lab tests.

`seed_league(db)` inserts one tiny league in a single call, so every later leakage, rating and
backtest test runs in well under a second. It commits (the app opens its own sessions, and a
committed seed is the only kind another connection can see; the autouse cleanup in
tests/conftest.py truncates it before the next test). Calling it twice in one test is a no-op.

Shape
-----
* Teams AAA, BBB, CCC, DDD. Seasons 2023 and 2024, regular-season weeks 1 to 3.
* Two games per week, every team plays every week, and every pair meets at least once:
  week 1 is AAA-BBB and CCC-DDD, week 2 is AAA-CCC and BBB-DDD, week 3 is AAA-DDD and BBB-CCC.
  The home side alternates with (season + week) parity.
* Played games: all of 2023 and 2024 weeks 1-2. 2024 week 3 is unplayed: ESPN state 'pre', null
  scores, no plays, no team-game rows. Its nflverse_games row still has kickoff and closing lines,
  exactly like an upcoming game does in production.
* kickoff_utc is Sunday 17:00 UTC of the week (tz-aware); gametime is '13:00'.
* nflverse game ids look like `2023_01_BBB_AAA` (season_week_away_home); ESPN ids are `4<season><week><k>`.
* Closing lines follow team strength: spread_line has the nflverse sign (positive = home favored)
  and home_spread = -spread_line. They are benchmarks only, never features (D-09).

EPA constants (later plans assert against these)
------------------------------------------------
Every pass play by team T against defense D has EPA = OFF_PASS_EPA[T] + DEF_PASS_EPA[D]; every
rush play has EPA = OFF_RUSH_EPA[T] + DEF_RUSH_EPA[D]. The model is exactly additive with no noise,
so a ridge fit with a small alpha must recover these values up to shrinkage and centering.
A positive DEF_* value means that defense allows MORE expected points (a weak defense).

    OFF_PASS_EPA  {AAA: 0.20, BBB: 0.05, CCC: -0.05, DDD: -0.15}   AAA strong offense
    OFF_RUSH_EPA  {AAA: 0.05, BBB: 0.02, CCC: -0.02, DDD: -0.08}
    DEF_PASS_EPA  {AAA: -0.10, BBB: -0.02, CCC: 0.04, DDD: 0.12}   DDD weak defense
    DEF_RUSH_EPA  {AAA: -0.04, BBB: -0.01, CCC: 0.01, DDD: 0.04}

Each team plays 40 pass plays (pass_attempt=1, play_type 'pass') and 25 rush plays
(rush_attempt=1, play_type 'run') per game. The matching nflverse_team_game rows carry plays=65,
n_epa=65, pass_att=40, rush_att=25 and sum_epa equal to the sum of those plays (side 'off' for the
possessing team, side 'def' for the defending team, which records EPA allowed).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

from sqlalchemy import insert

from src.models import Game, NflverseGame, NflversePlay, NflverseTeamGame

TEAMS = ("AAA", "BBB", "CCC", "DDD")
SEASONS = (2023, 2024)
WEEKS = (1, 2, 3)

OFF_PASS_EPA = {"AAA": 0.20, "BBB": 0.05, "CCC": -0.05, "DDD": -0.15}
OFF_RUSH_EPA = {"AAA": 0.05, "BBB": 0.02, "CCC": -0.02, "DDD": -0.08}
DEF_PASS_EPA = {"AAA": -0.10, "BBB": -0.02, "CCC": 0.04, "DDD": 0.12}
DEF_RUSH_EPA = {"AAA": -0.04, "BBB": -0.01, "CCC": 0.01, "DDD": 0.04}

PASS_PLAYS = 40
RUSH_PLAYS = 25

# Team strength drives scores and closing lines (not the EPA constants above).
STRENGTH = {"AAA": 3, "BBB": 1, "CCC": -1, "DDD": -3}
ESPN_TEAM_ID = {"AAA": "1", "BBB": "2", "CCC": "3", "DDD": "4"}

# Pairings by week; the first team is the "x" side that is home on even (season + week).
_PAIRINGS = {
    1: (("AAA", "BBB"), ("CCC", "DDD")),
    2: (("AAA", "CCC"), ("BBB", "DDD")),
    3: (("AAA", "DDD"), ("BBB", "CCC")),
}
UNPLAYED = (2024, 3)


def _first_sunday(season: int) -> date:
    day = date(season, 9, 7)  # the first Sunday on or after Sept 7
    return day + timedelta(days=(6 - day.weekday()) % 7)


def kickoff_for(season: int, week: int) -> datetime:
    """Sunday 17:00 UTC of the given week (tz-aware)."""
    start = _first_sunday(season) + timedelta(days=7 * (week - 1))
    return datetime(start.year, start.month, start.day, 17, 0, tzinfo=timezone.utc)


def _moneylines(spread_line: float) -> tuple[int, int]:
    """(home, away) American moneylines for a home-favored-positive spread."""
    favorite = -int(100 + 20 * abs(spread_line))
    underdog = int(100 + 18 * abs(spread_line))
    return (favorite, underdog) if spread_line > 0 else (underdog, favorite)


def _fixtures():
    """Yield one dict per scheduled game, in a stable order."""
    for season in SEASONS:
        for week in WEEKS:
            for k, (x, y) in enumerate(_PAIRINGS[week], start=1):
                home, away = (x, y) if (season + week) % 2 == 0 else (y, x)
                margin = STRENGTH[home] - STRENGTH[away] + 1  # odd, so never a tie
                played = (season, week) != UNPLAYED
                spread_line = float(margin) + 0.5
                home_ml, away_ml = _moneylines(spread_line)
                kickoff = kickoff_for(season, week)
                yield {
                    "game_id": f"{season}_{week:02d}_{away}_{home}",
                    "espn": f"4{season}{week:02d}{k}",
                    "season": season, "week": week, "home": home, "away": away,
                    "kickoff": kickoff, "played": played,
                    "home_score": (20 + max(margin, 0)) if played else None,
                    "away_score": (20 + max(-margin, 0)) if played else None,
                    "spread_line": spread_line, "home_ml": home_ml, "away_ml": away_ml,
                    "total_line": 41.5 + k,
                }


def _plays_for(fx: dict) -> tuple[list[dict], list[dict]]:
    """Return (play rows, team_game rows) for one played game."""
    plays: list[dict] = []
    sums: dict[tuple[str, str], float] = {}
    naive_date = fx["kickoff"].replace(tzinfo=None)
    play_id = 0
    for team, opp in ((fx["home"], fx["away"]), (fx["away"], fx["home"])):
        for kind, count, off, dfn in (
            ("pass", PASS_PLAYS, OFF_PASS_EPA, DEF_PASS_EPA),
            ("run", RUSH_PLAYS, OFF_RUSH_EPA, DEF_RUSH_EPA),
        ):
            epa = round(off[team] + dfn[opp], 6)
            for _ in range(count):
                play_id += 1
                plays.append({
                    "game_id": fx["game_id"], "play_id": play_id,
                    "season": fx["season"], "season_type": "REG", "week": fx["week"],
                    "game_date": naive_date, "home_team": fx["home"], "away_team": fx["away"],
                    "posteam": team, "defteam": opp, "play_type": kind, "qtr": 1, "down": 1,
                    "epa": epa, "success": 1 if epa > 0 else 0,
                    "pass_attempt": 1 if kind == "pass" else 0,
                    "rush_attempt": 1 if kind == "run" else 0,
                    "qb_dropback": 1 if kind == "pass" else 0,
                    "sack": 0, "qb_scramble": 0, "qb_spike": 0, "qb_kneel": 0,
                    "two_point_attempt": 0,
                })
                sums[(team, "off")] = sums.get((team, "off"), 0.0) + epa
                sums[(opp, "def")] = sums.get((opp, "def"), 0.0) + epa
    team_rows = []
    for (team, side), total in sorted(sums.items()):
        opp = fx["away"] if team == fx["home"] else fx["home"]
        n_plays = PASS_PLAYS + RUSH_PLAYS
        team_bias = TEAMS.index(team) + 1
        team_rows.append({
            "game_id": fx["game_id"], "team": team, "side": side,
            "season": fx["season"], "season_type": "REG", "week": fx["week"],
            "game_date": naive_date, "opp": opp,
            "plays": n_plays, "sum_epa": round(total, 6),
            "n_epa": n_plays, "pass_att": PASS_PLAYS, "rush_att": RUSH_PLAYS,
            "sum_succ": float(28 + team_bias), "n_succ": n_plays,
            "sum_pass_oe": float(team_bias - 2), "n_pass_oe": PASS_PLAYS,
            "expl": 4 + team_bias, "rz_trips": 4, "rz_td": min(4, 1 + team_bias % 3),
            "pace_sec": float(n_plays * (26 + team_bias)), "pace_n": n_plays,
            "npace_sec": float(40 * (27 + team_bias)), "npace_n": 40,
            "sacks": 1 + team_bias % 3, "sack_d": PASS_PLAYS,
            "turnovers": 1 if (team_bias + fx["week"]) % 2 == 0 else 2,
        })
    return plays, team_rows


def seed_league(db) -> SimpleNamespace:
    """Insert the league (once per test) and return its ids.

    Returns a namespace with: teams, seasons, weeks, game_ids (all, in schedule order),
    played_ids, unplayed_ids, espn (nflverse id -> ESPN id), kickoff (nflverse id -> tz-aware
    datetime), fixtures (the raw dicts) and the four EPA constant dicts.
    """
    fixtures = list(_fixtures())
    ns = SimpleNamespace(
        teams=TEAMS, seasons=SEASONS, weeks=WEEKS, fixtures=fixtures,
        game_ids=[fx["game_id"] for fx in fixtures],
        played_ids=[fx["game_id"] for fx in fixtures if fx["played"]],
        unplayed_ids=[fx["game_id"] for fx in fixtures if not fx["played"]],
        espn={fx["game_id"]: fx["espn"] for fx in fixtures},
        kickoff={fx["game_id"]: fx["kickoff"] for fx in fixtures},
        OFF_PASS_EPA=OFF_PASS_EPA, OFF_RUSH_EPA=OFF_RUSH_EPA,
        DEF_PASS_EPA=DEF_PASS_EPA, DEF_RUSH_EPA=DEF_RUSH_EPA,
    )
    if db.get(NflverseGame, fixtures[0]["game_id"]) is not None:
        return ns  # already seeded in this test

    play_rows: list[dict] = []
    team_rows: list[dict] = []
    for fx in fixtures:
        kickoff = fx["kickoff"]
        db.add(NflverseGame(
            game_id=fx["game_id"], season=fx["season"], season_type="REG", week=fx["week"],
            gameday=kickoff.replace(tzinfo=None, hour=0, minute=0),
            home_team=fx["home"], away_team=fx["away"],
            home_score=fx["home_score"], away_score=fx["away_score"], espn=fx["espn"],
            gametime="13:00", kickoff_utc=kickoff,
            spread_line=fx["spread_line"], home_spread=-fx["spread_line"],
            total_line=fx["total_line"], home_moneyline=fx["home_ml"], away_moneyline=fx["away_ml"],
            roof="outdoors", surface="grass", stadium_id=f"STD_{fx['home']}",
            div_game=0, home_rest=7, away_rest=7,
        ))
        db.add(Game(
            espn_id=fx["espn"], sport="nfl", season=fx["season"], season_type=2, week=fx["week"],
            game_date=kickoff.replace(tzinfo=None),
            home_team_id=ESPN_TEAM_ID[fx["home"]], home_team_abbr=fx["home"],
            away_team_id=ESPN_TEAM_ID[fx["away"]], away_team_abbr=fx["away"],
            home_score=fx["home_score"], away_score=fx["away_score"],
            state="post" if fx["played"] else "pre", completed=fx["played"],
        ))
        if fx["played"]:
            plays, teams = _plays_for(fx)
            play_rows.extend(plays)
            team_rows.extend(teams)

    # One executemany each: a few hundred rows, a handful of statements.
    db.flush()
    db.execute(insert(NflversePlay.__table__), play_rows)
    db.execute(insert(NflverseTeamGame.__table__), team_rows)
    db.commit()
    return ns
