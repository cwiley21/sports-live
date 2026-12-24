"""nflverse-backed NFL box score for finished games (phase 30, SUB-04).

Everything is derived from nflverse_plays scoped by the nflverse game id, so
the numbers are per game (the per-week nflverse_player_stats table is not
used). New module on purpose: nfl.get_boxscore keeps its ESPN-only settlement
semantics and nothing here reaches bet grading.

nflfastR sets pass_attempt=1 and passer_player_id on sacks, so sacks are left
out of attempts; team Passing/Total Yards are net of sack yards (as ESPN shows
them). Offensive TDs skip plays with a lost fumble, so a defensive fumble-return
TD is not credited to the ball carrier or receiver (no td_team column is
ingested). ESPN's own box score stays authoritative whenever it answers.

nfl_boxscore_state contract for the gateway:
  "unknown"     no nflverse game with that ESPN id; gateway may try ESPN
  "pending"     game exists but is not final (live or upcoming); gateway may try ESPN
  "unpublished" final but nflverse has no plays yet; no ESPN call, show empty
  "published"   final with plays; body built from the DB, no ESPN call
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import case, func, select

from src.models import NflverseGame, NflversePlay, NflversePlayer
from src.nflverse.teams import normalise_abbr

_PASS_LABELS = ["C/ATT", "YDS", "TD", "INT"]
_RUSH_LABELS = ["CAR", "YDS", "AVG", "TD"]
_REC_LABELS = ["REC", "TGT", "YDS", "TD"]


def _iso(now: datetime | None) -> str:
    return (now or datetime.now(timezone.utc)).isoformat()


def _not_two_point():
    return func.coalesce(NflversePlay.two_point_attempt, 0) != 1


def _sum(cond, value=1):
    return func.coalesce(func.sum(case((cond, value), else_=0)), 0)


def _avg(yds: int, car: int) -> str:
    return f"{yds / car:.1f}" if car else "0.0"


def _int(v) -> int:
    return int(v or 0)


def _build_teams(db, nflverse_game_id: str, home_abbr: str, away_abbr: str) -> dict:
    """Return {"home": team dict, "away": team dict} in parse_boxscore_categories shape."""
    P = NflversePlay
    base = (P.game_id == nflverse_game_id, _not_two_point())
    completed = func.coalesce(P.complete_pass, 0) == 1
    # Offensive TD only: a lost fumble on the play means the defence scored (fumble return).
    td = (func.coalesce(P.touchdown, 0) == 1) & (func.coalesce(P.fumble_lost, 0) != 1)
    attempt = (func.coalesce(P.pass_attempt, 0) == 1) & (func.coalesce(P.sack, 0) != 1)

    passing = db.execute(
        select(
            P.posteam, P.passer_player_id, func.max(P.passer_player_name),
            _sum(completed), _sum(attempt),
            _sum(completed, func.coalesce(P.yards_gained, 0)),
            _sum(completed & td), _sum(func.coalesce(P.interception, 0) == 1),
        ).where(*base, P.passer_player_id.is_not(None))
        .group_by(P.posteam, P.passer_player_id)
    ).all()
    rushing = db.execute(
        select(
            P.posteam, P.rusher_player_id, func.max(P.rusher_player_name),
            _sum(func.coalesce(P.rush_attempt, 0) == 1),
            _sum(func.coalesce(P.rush_attempt, 0) == 1, func.coalesce(P.yards_gained, 0)),
            _sum((func.coalesce(P.rush_attempt, 0) == 1) & td),
        ).where(*base, P.rusher_player_id.is_not(None))
        .group_by(P.posteam, P.rusher_player_id)
    ).all()
    receiving = db.execute(
        select(
            P.posteam, P.receiver_player_id, func.max(P.receiver_player_name),
            _sum(completed), _sum(attempt),
            _sum(completed, func.coalesce(P.yards_gained, 0)), _sum(completed & td),
        ).where(*base, P.receiver_player_id.is_not(None))
        .group_by(P.posteam, P.receiver_player_id)
    ).all()
    turnovers: dict[str, int] = {}
    sack_yards: dict[str, int] = {}  # negative: yards lost on sacks, for net passing yards
    for r in db.execute(
        select(P.posteam, _sum(func.coalesce(P.interception, 0) == 1),
               _sum(func.coalesce(P.fumble_lost, 0) == 1),
               _sum(func.coalesce(P.sack, 0) == 1, func.coalesce(P.yards_gained, 0)))
        .where(*base, P.posteam.is_not(None)).group_by(P.posteam)
    ).all():
        team = normalise_abbr(r[0])
        turnovers[team] = _int(r[1]) + _int(r[2])
        sack_yards[team] = _int(r[3])

    ids = {r[1] for r in passing} | {r[1] for r in rushing} | {r[1] for r in receiving}
    players = {}
    if ids:
        for p in db.execute(select(NflversePlayer).where(NflversePlayer.gsis_id.in_(ids))).scalars():
            players[p.gsis_id] = p

    def athlete(pid, fallback, stats):
        p = players.get(pid)
        return {
            "id": p.espn_id if p is not None and p.espn_id else None,
            "name": (p.name if p is not None and p.name else None) or fallback or "Unknown",
            "position": p.position if p is not None else None,
            "jersey": None,
            "headshot": None,
            "stats": stats,
        }

    # side -> {"pass": [(athlete, yds)], ...}
    sides = {"home": {"passing": [], "rushing": [], "receiving": []},
             "away": {"passing": [], "rushing": [], "receiving": []}}

    def side_of(posteam):
        t = normalise_abbr(posteam)
        return "home" if t == home_abbr else "away" if t == away_abbr else None

    for team, pid, nm, comp, att, yds, ptd, ints in passing:
        s = side_of(team)
        if s is None or _int(att) == 0:
            continue
        sides[s]["passing"].append((athlete(pid, nm, {
            "C/ATT": f"{_int(comp)}/{_int(att)}", "YDS": _int(yds), "TD": _int(ptd), "INT": _int(ints)}),
            (_int(comp), _int(att), _int(yds), _int(ptd), _int(ints))))
    for team, pid, nm, car, yds, rtd in rushing:
        s = side_of(team)
        if s is None or _int(car) == 0:
            continue
        sides[s]["rushing"].append((athlete(pid, nm, {
            "CAR": _int(car), "YDS": _int(yds), "AVG": _avg(_int(yds), _int(car)), "TD": _int(rtd)}),
            (_int(car), _int(yds), _int(rtd))))
    for team, pid, nm, rec, tgt, yds, rtd in receiving:
        s = side_of(team)
        if s is None or _int(tgt) == 0:
            continue
        sides[s]["receiving"].append((athlete(pid, nm, {
            "REC": _int(rec), "TGT": _int(tgt), "YDS": _int(yds), "TD": _int(rtd)}),
            (_int(rec), _int(tgt), _int(yds), _int(rtd))))

    def ordered(rows):
        return [a for a, _ in sorted(rows, key=lambda r: (-r[0]["stats"]["YDS"], r[0]["name"]))]

    out = {}
    for side, abbr in (("home", home_abbr), ("away", away_abbr)):
        d = sides[side]
        pr = [v for _, v in d["passing"]]
        ru = [v for _, v in d["rushing"]]
        rc = [v for _, v in d["receiving"]]
        pass_yds = sum(v[2] for v in pr)
        net_pass_yds = pass_yds + sack_yards.get(abbr, 0)
        rush_yds = sum(v[1] for v in ru)
        rush_car = sum(v[0] for v in ru)
        cats = []
        if d["passing"]:
            cats.append({"name": "passing", "title": "Passing", "labels": _PASS_LABELS,
                         "totals": {"C/ATT": f"{sum(v[0] for v in pr)}/{sum(v[1] for v in pr)}",
                                    "YDS": pass_yds, "TD": sum(v[3] for v in pr),
                                    "INT": sum(v[4] for v in pr)},
                         "athletes": ordered(d["passing"])})
        if d["rushing"]:
            cats.append({"name": "rushing", "title": "Rushing", "labels": _RUSH_LABELS,
                         "totals": {"CAR": rush_car, "YDS": rush_yds, "AVG": _avg(rush_yds, rush_car),
                                    "TD": sum(v[2] for v in ru)},
                         "athletes": ordered(d["rushing"])})
        if d["receiving"]:
            cats.append({"name": "receiving", "title": "Receiving", "labels": _REC_LABELS,
                         "totals": {"REC": sum(v[0] for v in rc), "TGT": sum(v[1] for v in rc),
                                    "YDS": sum(v[2] for v in rc), "TD": sum(v[3] for v in rc)},
                         "athletes": ordered(d["receiving"])})
        out[side] = {
            "team": abbr,
            "categories": cats,
            "teamStats": [
                {"label": "Total Yards", "value": str(net_pass_yds + rush_yds)},
                {"label": "Passing Yards", "value": str(net_pass_yds)},
                {"label": "Rushing Yards", "value": str(rush_yds)},
                {"label": "Turnovers", "value": str(turnovers.get(abbr, 0))},
            ],
        }
    return out


def empty_boxscore(game_id: str, home_abbr: str, away_abbr: str, now: datetime | None = None) -> dict:
    return {
        "gameId": str(game_id),
        "teams": [],
        "homeTeam": {"team": home_abbr, "categories": [], "teamStats": []},
        "awayTeam": {"team": away_abbr, "categories": [], "teamStats": []},
        "lastUpdated": _iso(now),
    }


def nfl_boxscore_state(db, espn_id: str, now: datetime | None = None) -> tuple[str, dict | None]:
    game = db.execute(
        select(NflverseGame).where(NflverseGame.espn == str(espn_id)).limit(1)
    ).scalars().first()
    if game is None:
        return "unknown", None
    home = normalise_abbr(game.home_team)
    away = normalise_abbr(game.away_team)
    if game.home_score is None or game.away_score is None:
        return "pending", empty_boxscore(espn_id, home, away, now)
    has_plays = db.execute(
        select(NflversePlay.play_id).where(NflversePlay.game_id == game.game_id).limit(1)
    ).first() is not None
    if not has_plays:
        return "unpublished", empty_boxscore(espn_id, home, away, now)
    teams = _build_teams(db, game.game_id, home, away)
    return "published", {
        "gameId": str(espn_id),
        "teams": [teams["away"], teams["home"]],
        "homeTeam": teams["home"],
        "awayTeam": teams["away"],
        "lastUpdated": _iso(now),
    }
