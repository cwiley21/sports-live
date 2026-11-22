"""Synthetic player leagues for the player-stat tests (plan 15.1-19).

`seed_player_league(db, sport)` builds a deterministic league and commits it:

* NBA: 8 teams with 10 players each, 3 seasons (2020-2022) of 50 game days; each day every team plays once (4
  games), tip-off 00:00 UTC. A player's points are a per-player mean plus a pseudo-random swing; every 23rd
  player-game is a did-not-play row (no stat, no minutes).
* NFL: 6 teams with 3 running backs each, 3 seasons (2018-2020) of 12 weeks, three games a week on Sunday
  17:00 UTC. A running back's rush yards are a per-player mean plus a swing.

Everything is a regular-season (season_type 2) game with ESPN-style ids. The returned namespace has `games`
(list of dicts: espn_id, pk, tip, home, away, season, week), `players` (name -> Player row), and `pgs`
(dict (player name, espn game id) -> PlayerGameStat row) so a test can poison one stat line.

Prop helpers: `add_prop_history` and `add_prop_window` write a stored line and a capture-window ledger row.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Optional

from src.models import Game, LabPropWindow, Player, PlayerGameStat, PlayerPropHistory

NBA_TEAMS = [f"30{i}" for i in range(1, 9)]
NFL_TEAMS = [f"40{i}" for i in range(1, 7)]
NBA_SEASONS = (2020, 2021, 2022)
NFL_SEASONS = (2018, 2019, 2020)
NBA_DAYS = 50
NFL_WEEKS = 12


def _rounds(teams: list) -> list:
    ts = list(teams)
    rounds = []
    for _ in range(len(ts) - 1):
        rounds.append([(ts[i], ts[len(ts) - 1 - i]) for i in range(len(ts) // 2)])
        ts = [ts[0], ts[-1]] + ts[1:-1]
    return rounds


def _lcg(state: int) -> int:
    return (state * 1103515245 + 12345) % (2 ** 31)


def _add_game(db, espn_id, sport, season, week, tip, home, away, hs, as_) -> Game:
    g = Game(espn_id=espn_id, sport=sport, season=season, season_type=2, week=week, game_date=tip,
             home_team_id=home, home_team_abbr=f"T{home}", away_team_id=away, away_team_abbr=f"T{away}",
             home_score=hs, away_score=as_, state="post" if hs is not None else "pre",
             completed=hs is not None)
    db.add(g)
    db.flush()
    return g


def _add_player(db, sport: str, team: str, k: int) -> Player:
    name = f"Player {team} {k}"
    p = Player(espn_id=f"{sport[0]}{team}{k:02d}", sport=sport, name=name, search_name=name.lower(),
               current_team_id=team)
    db.add(p)
    db.flush()
    return p


def seed_player_league(db, sport: str = "nba", seasons: Optional[tuple] = None,
                       steps: Optional[int] = None) -> SimpleNamespace:
    nba = sport == "nba"
    teams = NBA_TEAMS if nba else NFL_TEAMS
    per_team = 10 if nba else 3
    seasons = seasons or (NBA_SEASONS if nba else NFL_SEASONS)
    rounds = _rounds(teams)
    players = {t: [_add_player(db, sport, t, k) for k in range(per_team)] for t in teams}
    means = {p.id: (6 + 2 * (p.id % 12)) if nba else (35 + 7 * (p.id % 8)) for t in teams for p in players[t]}
    games: list = []
    by_name: dict = {}
    pgs: dict = {}
    state = 987654
    n_rows = 0
    for season in seasons:
        for d in range(steps or (NBA_DAYS if nba else NFL_WEEKS)):
            for k, (a, b) in enumerate(rounds[d % len(rounds)]):
                home, away = (a, b) if (d // len(rounds)) % 2 == 0 else (b, a)
                if nba:
                    tip = datetime(season - 1, 10, 25, 0, 0) + timedelta(days=d)
                    eid, week = f"6{season}{d:03d}{k}", None
                else:
                    tip = datetime(season, 9, 6, 17, 0) + timedelta(days=7 * d)
                    eid, week = f"7{season}{d:02d}{k}", d + 1
                lines = []
                for team, opp, is_home in ((home, away, True), (away, home, False)):
                    for p in players[team]:
                        state = _lcg(state)
                        swing = (state >> 8) % 11 - 5
                        n_rows += 1
                        dnp = nba and n_rows % 23 == 0
                        value = max(0, means[p.id] + swing * (2 if not nba else 1))
                        lines.append((p, team, opp, is_home, dnp, value))
                total_home = sum(v for (_, tm, _, _, dn, v) in lines if tm == home and not dn)
                total_away = sum(v for (_, tm, _, _, dn, v) in lines if tm == away and not dn)
                g = _add_game(db, eid, sport, season, week, tip, home, away,
                              (total_home if nba else 20 + d % 7), (total_away if nba else 17 + d % 5))
                games.append({"espn_id": eid, "pk": g.id, "tip": tip, "home": home, "away": away,
                              "season": season, "week": week})
                for p, team, opp, is_home, dnp, value in lines:
                    row = PlayerGameStat(
                        player_id=p.id, game_id=g.id, team_id=team, opponent_team_id=opp,
                        home_away="home" if is_home else "away", did_not_play=bool(dnp), sport=sport,
                        season=season, season_type=2, game_date=tip)
                    if nba:
                        row.min = None if dnp else 20.0 + (p.id % 5) * 4
                        row.pts = None if dnp else int(value)
                        row.reb = None if dnp else int(value) // 3
                        row.ast = None if dnp else int(value) // 4
                        row.fg3m = None if dnp else int(value) // 6
                    else:
                        row.rush_att = int(value) // 4
                        row.rush_yds = int(value)
                        row.rec = 1
                        row.rec_tgts = 2
                        row.rec_yds = int(value) // 5
                    db.add(row)
                    pgs[(p.name, eid)] = row
    db.commit()
    for t in teams:
        for p in players[t]:
            by_name[p.name] = p
    return SimpleNamespace(games=games, players=by_name, pgs=pgs, sport=sport, teams=teams)


def add_prop_history(db, sport: str, game_id: str, name: str, stat_type: str, line: float, at: datetime,
                     team: str = "T") -> None:
    """One stored prop line. The Odds API names a player by display name, so player_id is the name."""
    db.add(PlayerPropHistory(game_id=game_id, sport=sport, player_id=name, player_name=name, team=team,
                             stat_type=stat_type, line=line, price=-110, source="s",
                             content_hash=hashlib.sha1(f"{game_id}{name}{stat_type}{at.isoformat()}{line}".encode()).hexdigest(),
                             fetched_at=at.astimezone(timezone.utc).replace(tzinfo=None)))


def add_prop_window(db, sport: str, game_id: str, label: str, at: datetime) -> None:
    db.add(LabPropWindow(sport=sport, game_id=game_id, label=label, captured_at=at, n_props=1))


def seed_lines(db, league, stat_type: str, *, every: int = 1, only_season: Optional[int] = None,
               offset: float = 0.5) -> int:
    """Open line (3 hours before tip) and closing line (10 minutes before) for each `every`-th player-game.

    The open line is the player's real stat plus `offset` minus 1 (a plausible line), the closing line is
    one point higher; returns the number of player-games given lines. Both capture windows are written once
    per game.
    """
    sport = league.sport
    n = 0
    windowed = set()
    for i, ((name, eid), row) in enumerate(sorted(league.pgs.items())):
        if i % every or row.did_not_play:
            continue
        if only_season is not None and row.season != only_season:
            continue
        value = row.pts if sport == "nba" else row.rush_yds
        tip = row.game_date.replace(tzinfo=timezone.utc)
        open_at, close_at = tip - timedelta(hours=3), tip - timedelta(minutes=10)
        add_prop_history(db, sport, eid, name, stat_type, float(value) - 1 + offset, open_at)
        add_prop_history(db, sport, eid, name, stat_type, float(value) + offset, close_at)
        if eid not in windowed:
            windowed.add(eid)
            add_prop_window(db, sport, eid, "open", open_at)
            add_prop_window(db, sport, eid, "T-10m", close_at)
        n += 1
    db.commit()
    return n
