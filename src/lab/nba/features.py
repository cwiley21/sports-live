"""Leak-free pregame features for NBA games, built from ESPN-id keyed data only.

Learner notes.
* Why Elo. A single number per team that moves after every result is the simplest rating that already
  beats "who has the better record". The same `compute_elo` serves the NFL; here it is called with NBA
  settings (a bigger home-court edge in rating points, a slower carry between seasons).
* Why as_of. Every game has a prediction time, `as_of = tip-off - 60 minutes`. A feature may only use
  results that were knowable strictly before it. A game that tipped off 3 hours before `as_of` is not over
  yet, so its result counts only once `RESULT_LAG` (src/lab/availability.py) has passed since its tip-off.
  The lag rule is imported, never rewritten here.
* Why rest in Eastern days. Players and schedulers think in local evenings: a 7:00 pm game and a 10:00 pm
  game on the same evening are the same "day", even though one tips at 00:00 UTC and the other at 03:00 UTC.
  Rest and back-to-back flags therefore count US Eastern calendar days between tip-offs.
* Pooled, not averaged. Net rating over a window is 100 * (sum of points margin) / (sum of possessions),
  never a mean of per-game ratings, so a short game does not weigh as much as a long one.

Keys. Frames are indexed by the ESPN game id. `features` carries the requested keys plus `as_of`,
`kickoff_utc` (aware UTC), `season` and `block` (a stateless ISO-week fold block of the Eastern date).
`provenance` has the latest source timestamp each value depends on, always strictly before `as_of`.

Session rule (X-1, see src/lab/pregame/build.py). Both reads happen first, then `db.commit()` ends the
transaction before any CPU work, so no connection idles inside a transaction. SQL is `text()` with no
caller value formatted into it.
"""
from __future__ import annotations

from bisect import bisect_left
from datetime import date, datetime, timedelta, timezone
from typing import Iterable, Optional

import pandas as pd
from sqlalchemy import text

from src.lab.availability import RESULT_LAG, result_known_at
from src.lab.baselines.elo import compute_elo
from src.lab.nba import EASTERN, REG_SEASON_TYPE, SPORT
from src.lab.pregame.build import LEAD_MINUTES
from src.lab.pregame.catalog import CATALOG, SPORT_NBA

NBA_ELO_K = 20.0
NBA_ELO_HFA = 100.0
NBA_ELO_CARRY = 0.75
REST_CAP = 7
MIN_NET_GAMES = 3
L10_WINDOW = 10

NBA_FEATURE_KEYS: tuple[str, ...] = (
    "nba_elo_diff", "nba_rest_diff", "nba_net_rtg_season_diff", "nba_net_rtg_l10_diff",
    "nba_b2b_home", "nba_b2b_away",
)
# the two lists must never drift: the catalog is what models and experiment specs validate against
assert NBA_FEATURE_KEYS == tuple(k for k, d in CATALOG.items() if d.sport == SPORT_NBA), \
    "NBA_FEATURE_KEYS differs from the nba entries of the pregame catalog"

_ELO_KEYS = ("nba_elo_diff",)
_REST_KEYS = ("nba_rest_diff", "nba_b2b_home", "nba_b2b_away")
_NET_KEYS = ("nba_net_rtg_season_diff", "nba_net_rtg_l10_diff")

_GAMES_SQL = text(
    "SELECT id, espn_id, season, game_date, home_team_id, away_team_id, home_score, away_score "
    "FROM games WHERE sport = :sport AND season_type = :season_type AND game_date IS NOT NULL "
    "ORDER BY game_date, espn_id"
)
_TEAM_GAME_SQL = text(
    "SELECT game_id, team_id, pts, opp_pts, poss_game FROM nba_team_game WHERE season_type = :season_type"
)


def _eastern_date(naive_utc: datetime) -> date:
    """The US Eastern calendar date of a stored (naive UTC) instant."""
    return naive_utc.replace(tzinfo=timezone.utc).astimezone(EASTERN).date()


def block_key(game_date_naive_utc: datetime) -> int:
    """Weekly fold block: iso_year * 100 + iso_week of the Eastern date (stateless, so any game maps alone)."""
    iso = _eastern_date(game_date_naive_utc).isocalendar()
    return int(iso[0]) * 100 + int(iso[1])


def _aware(naive_utc: datetime) -> pd.Timestamp:
    return pd.Timestamp(naive_utc).tz_localize("UTC")


def _scored(g: dict) -> bool:
    return g["hs"] is not None and g["as"] is not None


def _read(db, need_net: bool) -> tuple[list[dict], list]:
    rows = db.execute(_GAMES_SQL, {"sport": SPORT, "season_type": REG_SEASON_TYPE}).fetchall()
    games = [{"pk": int(r[0]), "espn": str(r[1]), "season": int(r[2]), "tip": r[3], "home": r[4], "away": r[5],
              "hs": r[6], "as": r[7]}
             for r in rows if r[2] is not None]
    team_rows: list = []
    if need_net:
        team_rows = [tuple(r) for r in db.execute(_TEAM_GAME_SQL, {"season_type": REG_SEASON_TYPE}).fetchall()]
    db.commit()  # X-1: nothing below touches the database
    return games, team_rows


def _elo(games: list[dict], team_pos: dict[str, list[int]], targets: list[int],
         as_of: dict[int, datetime]) -> tuple[dict[int, float], dict[int, datetime]]:
    """`nba_elo_diff` = home pre-game rating - away pre-game rating + home court, results known at as_of.

    Same structure as the NFL `elo_family`: one chronological pass records every pre-game rating (record then
    update, so a game's own result never reaches its own rating); a target is replayed only when one of its
    two teams has an earlier scored game that is still in flight at as_of (tip-off + RESULT_LAG >= as_of).
    """
    rows = [{"game_id": g["espn"], "season": g["season"], "home_team": g["home"], "away_team": g["away"],
             "home_score": g["hs"], "away_score": g["as"]} for g in games]
    kw = dict(k=NBA_ELO_K, hfa=NBA_ELO_HFA, season_carry=NBA_ELO_CARRY)
    pre = compute_elo(rows, **kw)
    scored_by_team: dict[str, list[int]] = {}
    for i, g in enumerate(games):
        if _scored(g):
            for team in (g["home"], g["away"]):
                if team is not None:
                    scored_by_team.setdefault(team, []).append(i)

    values: dict[int, float] = {}
    stamps: dict[int, datetime] = {}
    for i in targets:
        g = games[i]
        if g["espn"] not in pre:
            continue
        in_flight: set[int] = set()
        newest: Optional[datetime] = None
        for team in (g["home"], g["away"]):
            earlier = scored_by_team.get(team, [])
            for j in reversed(earlier[:bisect_left(earlier, i)]):
                if result_known_at(games[j]["tip"]) >= as_of[i]:
                    in_flight.add(j)  # tipped off earlier but not finished by as_of
                    continue
                if newest is None or games[j]["tip"] > newest:
                    newest = games[j]["tip"]
                break
        p = pre[g["espn"]]
        if in_flight:
            replay = [dict(r, home_score=None, away_score=None) if j in in_flight else r
                      for j, r in enumerate(rows[:i + 1])]
            p = compute_elo(replay, **kw)[g["espn"]]
        values[i] = p.home_pre - p.away_pre + NBA_ELO_HFA
        if newest is not None:
            stamps[i] = newest
    return values, stamps


def _previous_in_season(games: list[dict], positions: list[int], k: int, as_of: datetime,
                        season: int) -> Optional[dict]:
    """The team's latest earlier game (tip-off before as_of) in the same season, or None."""
    for j in reversed(positions[:k]):
        prev = games[j]
        if prev["season"] != season:
            return None
        if prev["tip"] < as_of:
            return prev
    return None


def _rest(games: list[dict], team_pos: dict[str, list[int]], team_idx: dict[tuple[str, int], int],
          targets: list[int], as_of: dict[int, datetime]) -> tuple[dict[str, dict[int, float]], dict[int, datetime]]:
    out: dict[str, dict[int, float]] = {key: {} for key in _REST_KEYS}
    stamps: dict[int, datetime] = {}
    for i in targets:
        g = games[i]
        day = _eastern_date(g["tip"])
        gaps: dict[str, Optional[int]] = {}
        newest: Optional[datetime] = None
        for side in ("home", "away"):
            team = g[side]
            prev = None
            if team is not None and (team, i) in team_idx:
                prev = _previous_in_season(games, team_pos[team], team_idx[(team, i)], as_of[i], g["season"])
            if prev is None:
                gaps[side] = None
                continue
            gaps[side] = (day - _eastern_date(prev["tip"])).days
            if newest is None or prev["tip"] > newest:
                newest = prev["tip"]
        for side, key in (("home", "nba_b2b_home"), ("away", "nba_b2b_away")):
            if gaps[side] is not None:
                out[key][i] = 1.0 if gaps[side] == 1 else 0.0
        if gaps["home"] is not None and gaps["away"] is not None:
            out["nba_rest_diff"][i] = float(min(gaps["home"], REST_CAP) - min(gaps["away"], REST_CAP))
        if newest is not None:
            stamps[i] = newest
    return out, stamps


def _observations(games: list[dict], team_rows: list) -> dict[tuple[str, int], dict]:
    """Per (team, season) chronological lists of tips and cumulative margin and possessions.

    A game contributes only when the team-game row has points, opponent points and positive possessions: a
    null `poss_game` or a missing row is an excluded observation, never a zero.
    """
    by_game: dict[tuple[int, str], tuple] = {}
    for game_id, team_id, pts, opp_pts, poss in team_rows:
        if pts is None or opp_pts is None or poss is None or poss <= 0:
            continue
        by_game[(int(game_id), str(team_id))] = (float(pts - opp_pts), float(poss))
    obs: dict[tuple[str, int], dict] = {}
    for g in games:  # chronological, so every list below is sorted by tip-off
        for team in (g["home"], g["away"]):
            hit = by_game.get((g["pk"], team)) if team is not None else None
            if hit is None:
                continue
            entry = obs.setdefault((team, g["season"]), {"tips": [], "diff": [0.0], "poss": [0.0]})
            entry["tips"].append(g["tip"])
            entry["diff"].append(entry["diff"][-1] + hit[0])
            entry["poss"].append(entry["poss"][-1] + hit[1])
    return obs


def _net_rating(entry: Optional[dict], as_of: datetime, window: Optional[int]) -> tuple[Optional[float], Optional[datetime]]:
    """Pooled net rating over the team's known games (tip-off + RESULT_LAG strictly before as_of)."""
    if entry is None:
        return None, None
    cut = bisect_left(entry["tips"], as_of - RESULT_LAG)
    if cut < MIN_NET_GAMES:
        return None, None
    start = 0 if window is None else max(0, cut - window)
    poss = entry["poss"][cut] - entry["poss"][start]
    if poss <= 0:
        return None, None
    return 100.0 * (entry["diff"][cut] - entry["diff"][start]) / poss, entry["tips"][cut - 1]


def _net(games: list[dict], team_rows: list, targets: list[int],
         as_of: dict[int, datetime]) -> tuple[dict[str, dict[int, float]], dict[str, dict[int, datetime]]]:
    obs = _observations(games, team_rows)
    out: dict[str, dict[int, float]] = {key: {} for key in _NET_KEYS}
    stamps: dict[str, dict[int, datetime]] = {key: {} for key in _NET_KEYS}
    for i in targets:
        g = games[i]
        for key, window in (("nba_net_rtg_season_diff", None), ("nba_net_rtg_l10_diff", L10_WINDOW)):
            home, home_t = _net_rating(obs.get((g["home"], g["season"])), as_of[i], window)
            away, away_t = _net_rating(obs.get((g["away"], g["season"])), as_of[i], window)
            if home is None or away is None:
                continue
            out[key][i] = home - away
            stamps[key][i] = max(home_t, away_t)
    return out, stamps


def build_nba_features(db, game_ids: Optional[Iterable[str]] = None,
                       feature_keys: Optional[Iterable[str]] = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """As-of features for NBA regular-season games, indexed by ESPN game id.

    `game_ids` are ESPN ids (default: every regular-season game with a tip-off); targets may be unplayed.
    Raises ValueError for an unknown feature key or an unknown game id. A game with no `nba_team_game` rows
    gets NaN net-rating features and still gets Elo, rest and back-to-back values.
    """
    if feature_keys is None:
        keys = list(NBA_FEATURE_KEYS)
    else:
        wanted_keys = list(dict.fromkeys(feature_keys))
        unknown = [k for k in wanted_keys if k not in NBA_FEATURE_KEYS]
        if unknown:
            raise ValueError(f"unknown NBA feature keys: {unknown}")
        keys = [k for k in NBA_FEATURE_KEYS if k in wanted_keys]
    wanted = set(keys)

    games, team_rows = _read(db, bool(wanted & set(_NET_KEYS)))
    position = {g["espn"]: i for i, g in enumerate(games)}
    if game_ids is None:
        targets = list(range(len(games)))
    else:
        ids = [str(x) for x in dict.fromkeys(game_ids)]
        missing = [x for x in ids if x not in position]
        if missing:
            raise ValueError(f"unknown NBA game ids: {missing[:10]}")
        targets = sorted(position[x] for x in ids)

    as_of = {i: games[i]["tip"] - timedelta(minutes=LEAD_MINUTES) for i in targets}
    team_pos: dict[str, list[int]] = {}
    team_idx: dict[tuple[str, int], int] = {}
    for i, g in enumerate(games):
        for team in (g["home"], g["away"]):
            if team is not None:
                team_idx[(team, i)] = len(team_pos.setdefault(team, []))
                team_pos[team].append(i)

    index = pd.Index([games[i]["espn"] for i in targets], name="game_id")
    pos_of = {i: n for n, i in enumerate(targets)}
    values = pd.DataFrame(float("nan"), index=index, columns=keys)
    stamps = pd.DataFrame(pd.NaT, index=index, columns=keys, dtype="datetime64[ns, UTC]")

    def put(key: str, vals: dict[int, float], stamp: dict[int, datetime]) -> None:
        for i, v in vals.items():
            values.iat[pos_of[i], keys.index(key)] = v
            if i in stamp:
                stamps.iat[pos_of[i], keys.index(key)] = _aware(stamp[i])

    if wanted & set(_ELO_KEYS):
        v, s = _elo(games, team_pos, targets, as_of)
        put("nba_elo_diff", v, s)
    if wanted & set(_REST_KEYS):
        out, s = _rest(games, team_pos, team_idx, targets, as_of)
        for key in _REST_KEYS:
            if key in wanted:
                put(key, out[key], s)
    if wanted & set(_NET_KEYS):
        out, s = _net(games, team_rows, targets, as_of)
        for key in _NET_KEYS:
            if key in wanted:
                put(key, out[key], s[key])

    features = values.copy()
    features["as_of"] = pd.Series([_aware(as_of[i]) for i in targets], index=index, dtype="datetime64[ns, UTC]")
    features["kickoff_utc"] = pd.Series([_aware(games[i]["tip"]) for i in targets], index=index,
                                        dtype="datetime64[ns, UTC]")
    features["season"] = pd.Series([games[i]["season"] for i in targets], index=index, dtype="int64")
    features["block"] = pd.Series([block_key(games[i]["tip"]) for i in targets], index=index, dtype="int64")
    return features, stamps
