"""Read-side query service over the player-data tables.

All functions take a SQLAlchemy Session and return plain dicts/lists
(JSON-ready). Derived stats (averages, totals, percentages) are computed on
read; nothing derived is stored. Season averages/totals/splits use REGULAR
SEASON rows only (season_type == 2); preseason (1) and playoffs (3) appear in
game logs and in their own split blocks.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from src.ingest.parse_util import fold_name
from src.models import Game, Player, PlayerGameStat, PlayerStatus, TeamGameStat

PRESEASON, REGULAR, PLAYOFFS = 1, 2, 3

NBA_COLS = [
    "min", "pts", "reb", "oreb", "dreb", "ast", "stl", "blk", "tov", "pf",
    "fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "plus_minus",
]
NFL_GROUPS: dict[str, list[str]] = {
    "passing": ["pass_cmp", "pass_att", "pass_yds", "pass_td", "pass_int",
                "pass_sacks", "pass_sack_yds", "pass_rating"],
    "rushing": ["rush_att", "rush_yds", "rush_td", "rush_long"],
    "receiving": ["rec", "rec_tgts", "rec_yds", "rec_td", "rec_long"],
    "defense": ["def_tot", "def_solo", "def_sacks", "def_tfl", "def_pd",
                "def_qb_hits", "def_int", "def_int_yds", "def_int_td", "def_ff"],
    "fumbles": ["fum_lost"],
    "kicking": ["kick_fgm", "kick_fga", "kick_xpm", "kick_xpa", "kick_pts"],
}
NFL_COLS = [c for cols in NFL_GROUPS.values() for c in cols]
MLB_GROUPS: dict[str, list[str]] = {
    "batting": ["bat_ab", "bat_r", "bat_h", "bat_2b", "bat_3b", "bat_hr", "bat_rbi",
                "bat_bb", "bat_so", "bat_sb", "bat_hbp", "bat_pitches"],
    "pitching": ["pit_outs", "pit_h", "pit_r", "pit_er", "pit_bb", "pit_k", "pit_hr",
                 "pit_pitches", "pit_strikes", "pit_bf"],
}
MLB_COLS = [c for cols in MLB_GROUPS.values() for c in cols]
SPORT_COLS = {"nba": NBA_COLS, "nfl": NFL_COLS, "mlb": MLB_COLS}
# Sports whose game-log columns are split into groups (only groups with data are kept).
GROUPS: dict[str, dict[str, list[str]]] = {"nfl": NFL_GROUPS, "mlb": MLB_GROUPS}
_MLB_PITCHER_POS = {"SP", "RP", "P", "CL"}

# Header stat strip per sport / NFL position group.
STAT_STRIP: dict[str, list[str]] = {
    "nba": ["pts", "reb", "ast", "stl", "blk", "min"],
    "nfl:QB": ["pass_cmp", "pass_att", "pass_yds", "pass_td", "pass_int", "rush_yds"],
    "nfl:RB": ["rush_att", "rush_yds", "rush_td", "rec", "rec_yds", "rec_td"],
    "nfl:WR": ["rec", "rec_tgts", "rec_yds", "rec_td", "rush_yds"],
    "nfl:TE": ["rec", "rec_tgts", "rec_yds", "rec_td"],
    "nfl:DEF": ["def_tot", "def_solo", "def_sacks", "def_tfl", "def_pd", "def_int"],
    "nfl:K": ["kick_fgm", "kick_fga", "kick_xpm", "kick_xpa", "kick_pts"],
    "mlb:B": ["bat_ab", "bat_h", "bat_hr", "bat_rbi", "bat_bb", "bat_so"],
    "mlb:P": ["pit_outs", "pit_er", "pit_k", "pit_bb", "pit_h"],
}
# Stat used to rank players within a strip group (average, desc).
RANK_STAT: dict[str, str] = {
    "nba": "pts",
    "nfl:QB": "pass_yds",
    "nfl:RB": "rush_yds",
    "nfl:WR": "rec_yds",
    "nfl:TE": "rec_yds",
    "nfl:DEF": "def_tot",
    "nfl:K": "kick_pts",
    "mlb:B": "bat_h",
    "mlb:P": "pit_k",
}
# Per-team slots shown in "Top players" (ordered) and used to pair matchups.
TOP_SLOTS: dict[str, dict[str, int]] = {
    "nba": {"nba": 5},
    "nfl": {"nfl:QB": 1, "nfl:RB": 1, "nfl:WR": 2, "nfl:TE": 1, "nfl:DEF": 1},
    "mlb": {"mlb:B": 5, "mlb:P": 2},
}
_NFL_DEF_POS = {"DE", "DT", "NT", "DL", "LB", "ILB", "OLB", "MLB", "CB", "S", "FS", "SS", "DB"}
_NFL_STRIP_POS = {"FB": "RB", "HB": "RB", "PK": "K"}


def strip_key(sport: str, position_abbr: Optional[str]) -> str:
    if sport == "mlb":
        return "mlb:P" if (position_abbr or "").upper() in _MLB_PITCHER_POS else "mlb:B"
    if sport != "nfl":
        return sport
    pos = (position_abbr or "").upper()
    pos = _NFL_STRIP_POS.get(pos, pos)
    if pos in ("QB", "RB", "WR", "TE", "K"):
        return f"nfl:{pos}"
    if pos in _NFL_DEF_POS:
        return "nfl:DEF"
    return "nfl:QB"


def _cols(sport: str) -> list[str]:
    return SPORT_COLS[sport.lower()]


# --------------------------------------------------------------------------
# derive / aggregate
# --------------------------------------------------------------------------
def _ratio(n, d):
    if n is None or not d:
        return None
    return n / d


def derive(sport: str, totals: dict) -> dict:
    """Ratios from summed totals; None on zero/missing denominators."""
    t = totals or {}
    if sport.lower() == "nba":
        pts, reb, ast = t.get("pts"), t.get("reb"), t.get("ast")
        fga, fta = t.get("fga"), t.get("fta")
        ts_den = None if fga is None or fta is None else 2 * (fga + 0.44 * fta)
        pra = None if None in (pts, reb, ast) else pts + reb + ast
        return {
            "fg_pct": _ratio(t.get("fgm"), fga),
            "fg3_pct": _ratio(t.get("fg3m"), t.get("fg3a")),
            "ft_pct": _ratio(t.get("ftm"), fta),
            "ts_pct": _ratio(pts, ts_den),
            "pra": pra,
        }
    if sport.lower() == "mlb":
        ab, h, bb = t.get("bat_ab"), t.get("bat_h"), t.get("bat_bb")
        hbp = t.get("bat_hbp") or 0
        d2, d3, hr = t.get("bat_2b"), t.get("bat_3b"), t.get("bat_hr")
        obp = None
        if None not in (ab, h, bb):
            obp = _ratio(h + bb + hbp, ab + bb + hbp)
        slg = None
        if None not in (ab, h, d2, d3, hr):
            slg = _ratio((h - d2 - d3 - hr) + 2 * d2 + 3 * d3 + 4 * hr, ab)
        outs, er = t.get("pit_outs"), t.get("pit_er")
        pbb, ph, pk = t.get("pit_bb"), t.get("pit_h"), t.get("pit_k")
        return {
            "avg": _ratio(h, ab),
            "obp": obp,
            "slg": slg,
            "ops": None if obp is None or slg is None else obp + slg,
            "era": None if er is None else _ratio(27 * er, outs),
            "whip": None if pbb is None or ph is None else _ratio(3 * (pbb + ph), outs),
            "k_per_9": None if pk is None else _ratio(27 * pk, outs),
        }
    if sport.lower() != "nfl":
        return {}
    return {
        "comp_pct": _ratio(t.get("pass_cmp"), t.get("pass_att")),
        "yds_per_att": _ratio(t.get("pass_yds"), t.get("pass_att")),
        "yds_per_carry": _ratio(t.get("rush_yds"), t.get("rush_att")),
        "yds_per_rec": _ratio(t.get("rec_yds"), t.get("rec")),
    }


def _aggregate(sport: str, rows: list) -> dict:
    """{games, averages, totals, derived} over non-DNP rows (non-null aware)."""
    sport = sport.lower()
    played = [r for r in rows if not r.did_not_play]
    totals: dict[str, Any] = {}
    averages: dict[str, Any] = {}
    for c in _cols(sport):
        vals = [getattr(r, c) for r in played if getattr(r, c) is not None]
        totals[c] = sum(vals) if vals else None
        averages[c] = (sum(vals) / len(vals)) if vals else None
    derived = derive(sport, totals)
    if sport == "nba" and played and derived.get("pra") is not None:
        averages["pra"] = derived["pra"] / len(played)
    if sport == "mlb":
        derived["games_batting"] = sum(1 for r in played if r.bat_ab is not None)
        derived["games_pitching"] = sum(1 for r in played if r.pit_outs is not None)
    return {"games": len(played), "averages": averages, "totals": totals, "derived": derived}


def _result(row, game) -> dict:
    if game is None or game.home_score is None or game.away_score is None:
        return {"result": None, "team_score": None, "opponent_score": None}
    if row.home_away == "home":
        ts, os_ = game.home_score, game.away_score
    else:
        ts, os_ = game.away_score, game.home_score
    res = "W" if ts > os_ else "L" if ts < os_ else "T"
    return {"result": res, "team_score": ts, "opponent_score": os_}


def _find_player(db: Session, sport: str, espn_id: str) -> Optional[Player]:
    return (
        db.query(Player)
        .filter(Player.sport == sport.lower(), Player.espn_id == str(espn_id))
        .first()
    )


def _player_rows(db: Session, player: Player, season=None, opponent=None):
    """(PlayerGameStat, Game) pairs, newest first."""
    q = (
        db.query(PlayerGameStat, Game)
        .join(Game, Game.id == PlayerGameStat.game_id)
        .filter(PlayerGameStat.player_id == player.id)
    )
    if season is not None:
        q = q.filter(PlayerGameStat.season == season)
    if opponent is not None:
        q = q.filter(PlayerGameStat.opponent_team_id == str(opponent))
    return q.order_by(PlayerGameStat.game_date.desc(), PlayerGameStat.id.desc()).all()


def _log_rows(sport: str, pairs: list) -> list[dict]:
    sport = sport.lower()
    cols = _cols(sport)
    if sport in GROUPS:
        keep: list[str] = []
        for cs in GROUPS[sport].values():
            if any(getattr(r, c) is not None for r, _ in pairs for c in cs):
                keep.extend(cs)
        cols = keep
    out = []
    for r, g in pairs:
        row = {
            "game_espn_id": g.espn_id,
            "date": r.game_date.isoformat() if r.game_date else None,
            "season": r.season,
            "season_type": r.season_type,
            "week": g.week,
            "opponent_abbr": r.opponent_abbr,
            "opponent_team_id": r.opponent_team_id,
            "home_away": r.home_away,
            "did_not_play": bool(r.did_not_play),
            "starter": r.starter,
        }
        row.update(_result(r, g))
        for c in cols:
            row[c] = None if r.did_not_play else getattr(r, c)
        out.append(row)
    return out


def _reg(pairs):
    return [r for r, _ in pairs if r.season_type == REGULAR]


# --------------------------------------------------------------------------
# search / profile
# --------------------------------------------------------------------------
def search_players(db: Session, q: str, sport: Optional[str] = None, limit: int = 10) -> list[dict]:
    f = fold_name(q)
    if not f:
        return []
    query = db.query(Player).filter(Player.search_name.like(f"%{f}%"))
    if sport:
        query = query.filter(Player.sport == sport.lower())
    players = query.all()
    if not players:
        return []
    counts = dict(
        db.query(PlayerGameStat.player_id, func.count(PlayerGameStat.id))
        .filter(PlayerGameStat.player_id.in_([p.id for p in players]))
        .group_by(PlayerGameStat.player_id)
        .all()
    )
    players.sort(key=lambda p: (
        0 if (p.search_name or "").startswith(f) else 1,
        -counts.get(p.id, 0),
        p.search_name or "",
    ))
    return [
        {
            "espn_id": p.espn_id,
            "sport": p.sport,
            "name": p.name,
            "position_abbr": p.position_abbr,
            "current_team_abbr": p.current_team_abbr,
            "headshot_url": p.headshot_url,
        }
        for p in players[:limit]
    ]


def _season_label(sport: str, year: Optional[int]) -> Optional[str]:
    if year is None:
        return None
    try:
        from src.ingest.sports import get_parser
        return get_parser(sport).season_label(year)
    except Exception:
        return str(year)


def _current_season(sport: str, latest: Optional[int]) -> Optional[int]:
    try:
        from src.ingest.sports import get_parser
        return get_parser(sport).current_espn_year()
    except Exception:
        return latest


def get_player_profile(
    db: Session, sport: str, espn_id: str, current_season: Optional[int] = None
) -> Optional[dict]:
    sport = sport.lower()
    p = _find_player(db, sport, espn_id)
    if p is None:
        return None
    st = db.query(PlayerStatus).filter(PlayerStatus.player_id == p.id).first()
    status = None
    if st is not None:
        status = {
            "injury_status": st.injury_status,
            "injury_detail": st.injury_detail,
            "expected_return": st.expected_return,
            "roster_status": st.roster_status,
        }
    reg_seasons = sorted(
        {
            s for (s,) in db.query(PlayerGameStat.season)
            .filter(
                PlayerGameStat.player_id == p.id,
                PlayerGameStat.season_type == REGULAR,
                PlayerGameStat.did_not_play == False,  # noqa: E712
            )
            .distinct()
            if s is not None
        },
        reverse=True,
    )
    all_seasons = sorted(
        {s for (s,) in db.query(PlayerGameStat.season).filter(PlayerGameStat.player_id == p.id).distinct() if s is not None},
        reverse=True,
    )
    latest = db.query(func.max(Game.season)).filter(Game.sport == sport).scalar()
    cur = current_season if current_season is not None else _current_season(sport, latest)
    default = cur if cur in reg_seasons else (reg_seasons[0] if reg_seasons else None)
    fallback = default is not None and default != (latest if latest is not None else default)

    strip = None
    if default is not None:
        agg = _aggregate(sport, _reg(_player_rows(db, p, season=default)))
        keys = STAT_STRIP[strip_key(sport, p.position_abbr)]
        strip = {
            "season": default,
            "games": agg["games"],
            "averages": {k: agg["averages"].get(k) for k in keys},
            "totals": {k: agg["totals"].get(k) for k in keys},
            "derived": agg["derived"],
        }

    incomplete = sorted(
        {
            s for (s,) in db.query(Game.season)
            .filter(Game.sport == sport, Game.completed == True, Game.box_ingested_at.is_(None))  # noqa: E712
            .distinct()
            if s is not None
        },
        reverse=True,
    )
    return {
        "espn_id": p.espn_id,
        "sport": p.sport,
        "name": p.name,
        "first_name": p.first_name,
        "last_name": p.last_name,
        "position_abbr": p.position_abbr,
        "position_name": p.position_name,
        "jersey": p.jersey,
        "headshot_url": p.headshot_url,
        "current_team_id": p.current_team_id,
        "current_team_abbr": p.current_team_abbr,
        "experience_years": p.experience_years,
        "status": status,
        "seasons_available": [
            {"season": s, "label": _season_label(sport, s)} for s in all_seasons
        ],
        "default_season": default,
        "season_label": _season_label(sport, default),
        "fallback": bool(fallback),
        "incomplete_seasons": incomplete,
        "stat_strip": strip,
    }


def get_game_log(db: Session, sport: str, espn_id: str, season: int,
                 season_type: Optional[int] = None) -> list[dict]:
    p = _find_player(db, sport, espn_id)
    if p is None:
        return []
    pairs = _player_rows(db, p, season=season)
    if season_type is not None:
        pairs = [(r, g) for r, g in pairs if r.season_type == season_type]
    return _log_rows(sport, pairs)


def get_seasons(db: Session, sport: str, espn_id: str) -> list[dict]:
    p = _find_player(db, sport, espn_id)
    if p is None:
        return []
    by_season: dict[int, list] = {}
    for r in _reg(_player_rows(db, p)):
        by_season.setdefault(r.season, []).append(r)
    out = []
    for s in sorted(by_season, reverse=True):
        agg = _aggregate(sport, by_season[s])
        if agg["games"] == 0:
            continue
        out.append({
            "season": s,
            "season_label": _season_label(sport, s),
            "games_played": agg["games"],
            "averages": agg["averages"],
            "totals": agg["totals"],
            "derived": agg["derived"],
        })
    return out


# --------------------------------------------------------------------------
# splits / matchups
# --------------------------------------------------------------------------
def _block(sport: str, label: str, rows: list) -> dict:
    a = _aggregate(sport, rows)
    return {"label": label, "games": a["games"], "averages": a["averages"],
            "totals": a["totals"], "derived": a["derived"]}


def get_splits(db: Session, sport: str, espn_id: str, season: Optional[int] = None) -> Optional[dict]:
    p = _find_player(db, sport, espn_id)
    if p is None:
        return None
    rows = [r for r, _ in _player_rows(db, p, season=season) if not r.did_not_play]
    reg = [r for r in rows if r.season_type == REGULAR]  # newest first
    return {
        "season": season,
        "scope": "season" if season is not None else "career",
        "overall": _block(sport, "Overall", reg),
        "last_5": _block(sport, "Last 5", reg[:5]),
        "last_10": _block(sport, "Last 10", reg[:10]),
        "home": _block(sport, "Home", [r for r in reg if r.home_away == "home"]),
        "away": _block(sport, "Away", [r for r in reg if r.home_away == "away"]),
        "preseason": _block(sport, "Preseason", [r for r in rows if r.season_type == PRESEASON]),
        "regular": _block(sport, "Regular Season", reg),
        "playoffs": _block(sport, "Playoffs", [r for r in rows if r.season_type == PLAYOFFS]),
    }


def _league_team_ids(db: Session, sport: str) -> set[str]:
    return {
        t for (t,) in db.query(TeamGameStat.team_id)
        .filter(TeamGameStat.sport == sport, TeamGameStat.season_type == REGULAR)
        .distinct()
    }


def _available_opponents(db: Session, sport: str, player: Player, season: Optional[int]) -> list[dict]:
    league = _league_team_ids(db, sport)
    faced: dict[str, Optional[str]] = {}
    for r, _ in _player_rows(db, player, season=season):
        if r.did_not_play or not r.opponent_team_id or r.opponent_team_id not in league:
            continue
        faced.setdefault(r.opponent_team_id, r.opponent_abbr)
    return sorted(
        ({"team_id": t, "abbr": a} for t, a in faced.items()),
        key=lambda d: d["abbr"] or "",
    )


def get_vs_opponent(db: Session, sport: str, espn_id: str, opponent_team_id: str,
                    season: Optional[int] = None) -> Optional[dict]:
    sport = sport.lower()
    p = _find_player(db, sport, espn_id)
    if p is None:
        return None
    available = _available_opponents(db, sport, p, season)
    pairs = _player_rows(db, p, season=season, opponent=opponent_team_id)
    agg = _aggregate(sport, _reg(pairs))
    return {
        "opponent_team_id": str(opponent_team_id),
        "season": season,
        "games": agg["games"],
        "averages": agg["averages"],
        "totals": agg["totals"],
        "derived": agg["derived"],
        "game_log": _log_rows(sport, pairs),
        "available_opponents": available,
    }


# --------------------------------------------------------------------------
# overview (bio, trends, highs, comparison, last 5, splits highlights)
# --------------------------------------------------------------------------
TREND_GAMES = 10


def _height_display(inches: Optional[float]) -> Optional[str]:
    if not inches:
        return None
    total = int(round(inches))
    return f"{total // 12}'{total % 12}\""


def _age(birth_date, today=None) -> Optional[int]:
    if birth_date is None:
        return None
    today = today or date.today()
    return today.year - birth_date.year - ((today.month, today.day) < (birth_date.month, birth_date.day))


def _bio(p: Player, today=None) -> dict:
    draft = None
    if p.draft_year or p.draft_round or p.draft_pick:
        draft = {"year": p.draft_year, "round": p.draft_round, "pick": p.draft_pick}
    return {
        "age": _age(p.birth_date, today),
        "birth_date": p.birth_date.isoformat() if p.birth_date else None,
        "height_in": p.height_in,
        "weight_lb": p.weight_lb,
        "height_display": _height_display(p.height_in),
        "college": p.college,
        "draft": draft,
        "years_pro": p.experience_years,
        "birth_place": p.birth_place,
    }


def _highs(keys: list[str], pairs: list) -> dict:
    """Max per key over (row, game) pairs given newest first; ties keep the most recent."""
    out: dict[str, Optional[dict]] = {}
    for k in keys:
        best = None
        for r, g in pairs:
            v = getattr(r, k, None)
            if v is None:
                continue
            if best is None or v > best["value"]:
                best = {
                    "value": v, "season": r.season, "game_id": g.espn_id,
                    "date": r.game_date.isoformat() if r.game_date else None,
                    "opp_abbr": r.opponent_abbr,
                }
        out[k] = best
    return out


def get_player_overview(
    db: Session, sport: str, espn_id: str, current_season: Optional[int] = None, today=None
) -> Optional[dict]:
    sport = sport.lower()
    p = _find_player(db, sport, espn_id)
    if p is None:
        return None
    prof = get_player_profile(db, sport, espn_id, current_season)
    season = prof["default_season"]
    keys = [k for k in STAT_STRIP[strip_key(sport, p.position_abbr)] if k in _cols(sport)]

    all_pairs = _player_rows(db, p)
    reg_pairs = [(r, g) for r, g in all_pairs if r.season_type == REGULAR and not r.did_not_play]
    season_pairs = [(r, g) for r, g in reg_pairs if r.season == season]

    season_agg = _aggregate(sport, [r for r, _ in season_pairs])
    career_agg = _aggregate(sport, [r for r, _ in reg_pairs])

    recent = list(reversed(season_pairs[:TREND_GAMES]))  # chronological
    trends = {
        "season": season,
        "stats": [
            {
                "key": k,
                "season_avg": season_agg["averages"].get(k),
                "points": [
                    {
                        "game_id": g.espn_id,
                        "date": r.game_date.isoformat() if r.game_date else None,
                        "opp_abbr": r.opponent_abbr,
                        "value": getattr(r, k),
                    }
                    for r, g in recent
                ],
            }
            for k in keys
        ],
    }
    splits = get_splits(db, sport, espn_id, season) if season is not None else None
    return {
        "espn_id": p.espn_id,
        "sport": p.sport,
        "default_season": season,
        "season_label": prof["season_label"],
        "keys": keys,
        "bio": _bio(p, today),
        "trends": trends,
        "highs": {"career": _highs(keys, reg_pairs), "season": _highs(keys, season_pairs)},
        "comparison": [
            {"key": k, "season_avg": season_agg["averages"].get(k),
             "career_avg": career_agg["averages"].get(k)}
            for k in keys
        ],
        "injury": prof["status"],
        "last_5": _log_rows(sport, [(r, g) for r, g in all_pairs if r.season_type != PRESEASON][:5]),
        "splits": (
            {k: splits[k] for k in ("last_5", "last_10", "home", "away")} if splits else None
        ),
        "available_opponents": _available_opponents(db, sport, p, None),
    }


def _team_line(sport: str, t: TeamGameStat) -> dict:
    cols = {
        "nfl": ["total_yds", "pass_yds", "rush_yds", "turnovers", "top_seconds"],
        "nba": ["fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "reb", "ast", "tov"],
        "mlb": ["hits", "home_runs", "walks", "strikeouts", "errors", "lob"],
    }[sport]
    d = {"team_id": t.team_id, "team_abbr": t.team_abbr, "points": t.points_for}
    d.update({c: getattr(t, c) for c in cols})
    return d


def _avg_lines(lines: list[dict]) -> dict:
    keys = {k for l in lines for k in l if k not in ("team_id", "team_abbr")}
    out = {}
    for k in keys:
        vals = [l[k] for l in lines if l.get(k) is not None]
        out[k] = sum(vals) / len(vals) if vals else None
    return out


def get_team_vs_team(db: Session, sport: str, team_id: str, opponent_team_id: str,
                     season: Optional[int] = None, limit: int = 20) -> dict:
    sport = sport.lower()
    q = (
        db.query(TeamGameStat, Game)
        .join(Game, Game.id == TeamGameStat.game_id)
        .filter(
            TeamGameStat.sport == sport,
            TeamGameStat.team_id == str(team_id),
            TeamGameStat.opponent_team_id == str(opponent_team_id),
        )
    )
    if season is not None:
        q = q.filter(TeamGameStat.season == season)
    pairs = q.order_by(TeamGameStat.game_date.desc(), TeamGameStat.id.desc()).limit(limit).all()
    games, a_lines, b_lines = [], [], []
    for t, g in pairs:
        opp = (
            db.query(TeamGameStat)
            .filter(TeamGameStat.game_id == t.game_id, TeamGameStat.team_id == str(opponent_team_id))
            .first()
        )
        a = _team_line(sport, t)
        if opp is not None:
            b = _team_line(sport, opp)
        else:
            b = {"team_id": str(opponent_team_id), "team_abbr": t.opponent_abbr, "points": t.points_against}
        pf, pa = t.points_for, t.points_against
        res = None if pf is None or pa is None else "W" if pf > pa else "L" if pf < pa else "T"
        games.append({
            "game_espn_id": g.espn_id,
            "date": t.game_date.isoformat() if t.game_date else None,
            "season": t.season,
            "season_type": t.season_type,
            "week": g.week,
            "home_away": t.home_away,
            "result": res,
            "team": a,
            "opponent": b,
        })
        a_lines.append(a)
        b_lines.append(b)
    return {
        "team_id": str(team_id),
        "opponent_team_id": str(opponent_team_id),
        "season": season,
        "games": games,
        "averages": {"team": _avg_lines(a_lines), "opponent": _avg_lines(b_lines)},
    }


# --------------------------------------------------------------------------
# game matchups (top players + rank-paired matchups)
# --------------------------------------------------------------------------
def _is_out(status: Optional[str]) -> bool:
    s = (status or "").strip().lower()
    return s.startswith("out") or s.startswith("ir") or s.startswith("injured reserve")


def get_game_matchups(
    db: Session, sport: str, home_team_id: str, away_team_id: str,
    season: Optional[int] = None, per_team: int = 5,
) -> dict:
    """Top players per team + rank-paired matchups in a fixed number of queries."""
    sport = sport.lower()
    home_id, away_id = str(home_team_id), str(away_team_id)
    empty = {
        "season": season, "sport": sport,
        "home": {"team_id": home_id, "top_players": []},
        "away": {"team_id": away_id, "top_players": []},
        "matchups": [],
    }
    if season is None:
        latest = (
            db.query(func.max(PlayerGameStat.season))
            .filter(PlayerGameStat.sport == sport).scalar()
        )
        season = _current_season(sport, latest)
        # Fall back to the latest ingested season when the calendar season has no rows.
        if latest is not None and season != latest:
            has = (
                db.query(PlayerGameStat.id)
                .join(Player, Player.id == PlayerGameStat.player_id)
                .filter(PlayerGameStat.sport == sport, PlayerGameStat.season == season,
                        Player.current_team_id.in_([home_id, away_id]))
                .first()
            )
            if has is None:
                season = latest
        empty["season"] = season
    if season is None:
        return empty

    rows = (
        db.query(PlayerGameStat, Player)
        .join(Player, Player.id == PlayerGameStat.player_id)
        .filter(
            PlayerGameStat.sport == sport,
            PlayerGameStat.season == season,
            PlayerGameStat.season_type == REGULAR,
            Player.current_team_id.in_([home_id, away_id]),
        )
        .all()
    )
    by_player: dict[int, tuple[Player, list]] = {}
    for r, pl in rows:
        by_player.setdefault(pl.id, (pl, []))[1].append(r)
    if not by_player:
        return empty

    opp_of = {
        pl.id: (away_id if pl.current_team_id == home_id else home_id)
        for pl, _ in by_player.values()
    }
    vs_rows = (
        db.query(PlayerGameStat)
        .filter(
            PlayerGameStat.sport == sport,
            PlayerGameStat.season_type == REGULAR,
            PlayerGameStat.player_id.in_(list(by_player)),
            PlayerGameStat.opponent_team_id.in_([home_id, away_id]),
        )
        .all()
    )
    vs_by: dict[int, list] = {}
    for r in vs_rows:
        if r.opponent_team_id == opp_of.get(r.player_id):
            vs_by.setdefault(r.player_id, []).append(r)
    status = dict(
        db.query(PlayerStatus.player_id, PlayerStatus.injury_status)
        .filter(PlayerStatus.player_id.in_(list(by_player))).all()
    )

    def build(pl: Player, prow: list) -> Optional[dict]:
        key = strip_key(sport, pl.position_abbr)
        agg = _aggregate(sport, prow)
        if agg["games"] < 1:
            return None
        strip = STAT_STRIP[key]
        vs = _aggregate(sport, vs_by.get(pl.id, []))
        rank_key = RANK_STAT.get(key)
        return {
            "espn_id": pl.espn_id, "name": pl.name, "position": pl.position_abbr,
            "jersey": pl.jersey, "headshot_url": pl.headshot_url,
            "team_id": pl.current_team_id, "team_abbr": pl.current_team_abbr,
            "strip_key": key, "games": agg["games"],
            "season_avg": {k: agg["averages"].get(k) for k in strip},
            "rank_key": rank_key,
            "rank_value": agg["averages"].get(rank_key) if rank_key else None,
            "vs_opp": {"games": vs["games"], "avg": {k: vs["averages"].get(k) for k in strip}},
            "injury_status": status.get(pl.id),
        }

    built: dict[str, dict[str, list[dict]]] = {home_id: {}, away_id: {}}
    for pl, prow in by_player.values():
        b = build(pl, prow)
        if b is not None:
            built[pl.current_team_id].setdefault(b["strip_key"], []).append(b)
    for groups in built.values():
        for lst in groups.values():
            lst.sort(key=lambda d: (
                _is_out(d["injury_status"]),
                -(d["rank_value"] if d["rank_value"] is not None else -1),
                d["name"] or "",
            ))

    slots = dict(TOP_SLOTS.get(sport, {}))
    if sport == "nba":
        slots = {"nba": per_team}

    def pick(team: str) -> dict[str, list[dict]]:
        return {g: built[team].get(g, [])[:n] for g, n in slots.items()}

    hp, ap = pick(home_id), pick(away_id)
    matchups = []
    for g, n in slots.items():
        for k in range(n):
            h = hp[g][k] if k < len(hp[g]) else None
            a = ap[g][k] if k < len(ap[g]) else None
            if h is None and a is None:
                continue
            matchups.append({"group": g, "home": h, "away": a})
    return {
        "season": season, "sport": sport,
        "home": {"team_id": home_id, "top_players": [p for g in slots for p in hp[g]]},
        "away": {"team_id": away_id, "top_players": [p for g in slots for p in ap[g]]},
        "matchups": matchups,
    }


# --------------------------------------------------------------------------
# name matching (props -> player ids)
# --------------------------------------------------------------------------
# legacy, predates D-01 (Phase 11): name-only matching; do not extend or add callers
def match_players_by_names(db: Session, sport: str, names: list[str]) -> dict[str, Optional[str]]:
    """{original_name: espn_id} when exactly one player matches, else None. One query."""
    folded = {n: fold_name(n) for n in names}
    wanted = {f for f in folded.values() if f}
    groups: dict[str, set[str]] = {}
    if wanted:
        for sn, eid in (
            db.query(Player.search_name, Player.espn_id)
            .filter(Player.sport == sport.lower(), Player.search_name.in_(wanted))
            .all()
        ):
            groups.setdefault(sn, set()).add(eid)
    out: dict[str, Optional[str]] = {}
    for n, f in folded.items():
        ids = groups.get(f, set())
        out[n] = next(iter(ids)) if len(ids) == 1 else None
    return out


# legacy, predates D-01 (Phase 11): name-only matching; do not extend or add callers
def match_player_by_name(db: Session, sport: str, name: str,
                         team_abbr: Optional[str] = None) -> Optional[str]:
    f = fold_name(name)
    if not f:
        return None
    hits = db.query(Player).filter(Player.sport == sport.lower(), Player.search_name == f).all()
    if len(hits) > 1 and team_abbr:
        hits = [h for h in hits if (h.current_team_abbr or "").upper() == team_abbr.upper()]
    return hits[0].espn_id if len(hits) == 1 else None
