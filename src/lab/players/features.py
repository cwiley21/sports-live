"""Point-in-time player-game features (plan 15.1-19, LAB-151-04, -11, -12).

Learner notes
-------------
* One prediction is "how many points will this player score in this game". Its time is `as_of`, the tip-off
  or kickoff minus FEATURE_LEAD (60 minutes). A feature may only use earlier games whose RESULT is known by
  then, and a result counts as known only once RESULT_LAG (6 hours) has passed since that game's start
  (`result_known_at`, src/lab/availability.py). So a prior game j is usable for game i exactly when
  `start_j + 6h < start_i - 60min`, which also rules out the game itself and every later game.
* Vectorized, no per-player SQL. One load of every played player-game of the sport feeds the whole builder.
  Per player the games are sorted by start; "how many prior games are usable" is one `searchsorted`, and the
  windows are cumulative-sum differences, so a 10-game mean costs a subtraction, not a loop over games.
* `pl_prop_line` is the one market feature: the newest line stored strictly before as_of, from a non-closing
  capture window (`line_asof`). The closing line is read by `closing_line` for the benchmark column only and
  is never returned as a feature (D-09 applied to props).
* STAT_COLUMNS maps an allowlisted stat to a fixed typed column of player_game_stats. The load query below
  selects a fixed column list; nothing in it is built from request text.

Public interface: STAT_COLUMNS, MIN_PRIOR, build_player_features, load_played_games, count_player_games,
attach_prop_lines.
"""
from __future__ import annotations

import unicodedata
from typing import Iterable

import numpy as np
import pandas as pd
from sqlalchemy import text

from src.lab.availability import FEATURE_LEAD, RESULT_LAG
from src.lab.players.catalog import PROP_STAT_TYPES, STAT_COLUMNS, VOLUME_COLUMNS
from src.lab.prop_lines import closing_line, line_asof

MIN_PRIOR = 5            # a row is kept only with at least this many known prior played games
REST_CAP = 14.0
LAG_SECONDS = (RESULT_LAG + FEATURE_LEAD).total_seconds()   # a prior start must be earlier than start - this
_DAY = 86400.0
REG_SEASON_TYPE = 2      # ESPN regular season, both sports

# fixed column list: every allowlisted stat and usage column, plus the identity fields
_LOAD_SQL = text(
    "SELECT p.espn_id AS player_key, p.name AS player_name, g.espn_id AS game_id, g.season AS season, "
    "g.week AS week, g.game_date AS game_date, pgs.team_id AS team_id, pgs.opponent_team_id AS opp_team_id, "
    "pgs.home_away AS home_away, pgs.did_not_play AS did_not_play, pgs.min AS min, pgs.pts AS pts, "
    "pgs.reb AS reb, pgs.ast AS ast, pgs.fg3m AS fg3m, pgs.pass_yds AS pass_yds, pgs.pass_att AS pass_att, "
    "pgs.rush_yds AS rush_yds, pgs.rush_att AS rush_att, pgs.rec AS rec, pgs.rec_tgts AS rec_tgts, "
    "pgs.rec_yds AS rec_yds "
    "FROM player_game_stats pgs JOIN games g ON g.id = pgs.game_id JOIN players p ON p.id = pgs.player_id "
    "WHERE g.sport = :sport AND g.season_type = :season_type AND g.game_date IS NOT NULL "
    "AND g.espn_id IS NOT NULL AND g.season >= :first AND g.season <= :last"
)


def _count_sql(sport: str, column: str):
    """Rows load_played_games keeps: played (not DNP; NBA minutes > 0) with a value for the stat.

    `column` comes from the fixed STAT_COLUMNS dict, never from request text.
    """
    played = "AND pgs.did_not_play IS NOT TRUE " + ("AND pgs.min > 0 " if sport == "nba" else "")
    return text(
        "SELECT count(*) FROM player_game_stats pgs JOIN games g ON g.id = pgs.game_id "
        "WHERE g.sport = :sport AND g.season_type = :season_type AND g.game_date IS NOT NULL "
        "AND g.espn_id IS NOT NULL AND g.season >= :first AND g.season <= :last "
        f"{played}AND pgs.{column} IS NOT NULL"
    )


_COUNT_SQL = {key: _count_sql(key[0], column) for key, column in STAT_COLUMNS.items()}
_RAW_COLUMNS = ["player_key", "player_name", "game_id", "season", "week", "game_date", "team_id", "opp_team_id",
                "home_away", "did_not_play", "min", "pts", "reb", "ast", "fg3m", "pass_yds", "pass_att",
                "rush_yds", "rush_att", "rec", "rec_tgts", "rec_yds"]
FRAME_COLUMNS = ["player_key", "player_name", "game_id", "season", "block", "kickoff_utc", "team_id",
                 "opp_team_id", "home", "stat", "usage"]


def count_player_games(db, sport: str, stat: str, first: int, last: int) -> int:
    """How many rows load_played_games(db, sport, stat, first, last) would return (DNP and no-value excluded)."""
    sql = _COUNT_SQL[(sport, stat)]               # KeyError for anything off the allowlist
    n = int(db.execute(sql, {"sport": sport, "season_type": REG_SEASON_TYPE, "first": int(first),
                             "last": int(last)}).scalar() or 0)
    db.commit()  # X-1
    return n


def load_played_games(db, sport: str, stat: str, first: int, last: int) -> pd.DataFrame:
    """Every PLAYED regular-season player-game with a value for the stat, as one frame (FRAME_COLUMNS).

    game_id is the ESPN game id, block is the NFL week or the NBA weekly block, kickoff_utc is aware UTC.
    A player who did not play (did_not_play true, or zero minutes in the NBA) or has no value for the stat has
    no row: that is "no label".
    """
    column = STAT_COLUMNS[(sport, stat)]          # KeyError for anything off the allowlist
    usage_column = VOLUME_COLUMNS[(sport, stat)]
    rows = db.execute(_LOAD_SQL, {"sport": sport, "season_type": REG_SEASON_TYPE, "first": int(first),
                                  "last": int(last)}).fetchall()
    db.commit()  # X-1: end the read transaction before any pandas work
    raw = pd.DataFrame([tuple(r) for r in rows], columns=_RAW_COLUMNS)
    if raw.empty:
        return pd.DataFrame(columns=FRAME_COLUMNS)
    played = ~raw["did_not_play"].fillna(False).astype(bool)
    if sport == "nba":
        played &= raw["min"].fillna(0).astype(float) > 0
    value = pd.to_numeric(raw[column], errors="coerce")
    keep = (played & value.notna()).to_numpy()
    raw, value = raw[keep].reset_index(drop=True), value[keep].reset_index(drop=True)
    kick = pd.to_datetime(raw["game_date"], utc=True)
    out = pd.DataFrame({
        "player_key": raw["player_key"].astype(str), "player_name": raw["player_name"],
        "game_id": raw["game_id"].astype(str), "season": raw["season"].astype(int), "kickoff_utc": kick,
        "team_id": raw["team_id"], "opp_team_id": raw["opp_team_id"],
        "home": raw["home_away"].astype(str).str.lower().str.startswith("h"),
        "stat": value.astype(float),
        "usage": pd.to_numeric(raw[usage_column], errors="coerce").astype(float)})
    if sport == "nba":
        from src.lab.nba.features import block_key
        out["block"] = [block_key(t.to_pydatetime().replace(tzinfo=None)) for t in kick]
    else:
        out["block"] = raw["week"].fillna(0).astype(int)
    out = out[FRAME_COLUMNS]
    return out.sort_values(["kickoff_utc", "game_id", "player_key"], kind="stable").reset_index(drop=True)


# ---------------------------------------------------------------------------
# vectorized windows
# ---------------------------------------------------------------------------

def _seconds(kick: pd.Series) -> np.ndarray:
    return ((pd.to_datetime(kick, utc=True) - pd.Timestamp("1970-01-01", tz="UTC"))
            .dt.total_seconds().to_numpy(dtype=float))


def _cum(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    ok = np.isfinite(x)
    return (np.concatenate([[0.0], np.cumsum(np.where(ok, x, 0.0))]),
            np.concatenate([[0], np.cumsum(ok.astype(int))]))


def _window_mean(cs, cc, a, b, need: int) -> np.ndarray:
    """Mean of x[a:b] where at least `need` finite values exist, else NaN (a, b are index arrays)."""
    n = cc[b] - cc[a]
    with np.errstate(invalid="ignore", divide="ignore"):
        mean = (cs[b] - cs[a]) / np.where(n > 0, n, 1)
    return np.where(n >= need, mean, np.nan)


def _utc(seconds: np.ndarray) -> pd.Series:
    return pd.Series(pd.to_datetime(seconds, unit="s", utc=True))


def build_player_features(frame: pd.DataFrame, feature_keys: Iterable[str]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Features for every row of `frame` (one played player-game per row), without the prop line.

    `frame` needs player_key, game_id, season, kickoff_utc (aware UTC), opp_team_id, home, stat, usage.
    Returns (features, provenance), both indexed 0..n-1 like the reset frame. `features` has the requested
    pl_ columns plus `n_prior` (known prior played games; the keep rule is n_prior >= MIN_PRIOR) and `as_of`
    (aware UTC). `provenance.latest_source` is the latest result-known instant any value of the row depends
    on; it is always strictly before `as_of` (NaT when the player has no usable prior game).
    """
    keys = set(feature_keys)
    f = frame.reset_index(drop=True)
    n = len(f)
    kick_s = _seconds(f["kickoff_utc"]) if n else np.zeros(0)
    stat = f["stat"].to_numpy(dtype=float) if n else np.zeros(0)
    usage = f["usage"].to_numpy(dtype=float) if n else np.zeros(0)
    season = f["season"].to_numpy(dtype=int) if n else np.zeros(0, dtype=int)
    home = f["home"].to_numpy(dtype=bool) if n else np.zeros(0, dtype=bool)
    game_ids = f["game_id"].astype(str).to_numpy() if n else np.zeros(0, dtype=str)

    cols = {k: np.full(n, np.nan) for k in keys}
    n_prior = np.zeros(n, dtype=int)
    latest = np.full(n, np.nan)

    for idx in f.groupby("player_key", sort=False).indices.values():
        order = idx[np.lexsort((game_ids[idx], kick_s[idx]))]
        kk, st, us, se = kick_s[order], stat[order], usage[order], season[order]
        cnt = np.searchsorted(kk, kk - LAG_SECONDS, side="left")     # prior games usable at each row's as_of
        cs, cc = _cum(st)
        if "pl_stat_l5" in keys:
            cols["pl_stat_l5"][order] = _window_mean(cs, cc, np.maximum(cnt - 5, 0), cnt, 3)
        if "pl_stat_l10" in keys:
            cols["pl_stat_l10"][order] = _window_mean(cs, cc, np.maximum(cnt - 10, 0), cnt, 5)
        if "pl_stat_season" in keys:
            start = np.minimum(np.searchsorted(se, se, side="left"), cnt)
            cols["pl_stat_season"][order] = _window_mean(cs, cc, start, cnt, 3)
        if "pl_vol_l5" in keys:
            ucs, ucc = _cum(us)
            cols["pl_vol_l5"][order] = _window_mean(ucs, ucc, np.maximum(cnt - 5, 0), cnt, 3)
        has = cnt > 0
        last = np.where(has, kk[np.maximum(cnt - 1, 0)], np.nan)
        if "pl_rest_days" in keys:
            cols["pl_rest_days"][order] = np.where(has, np.minimum((kk - last) / _DAY, REST_CAP), np.nan)
        n_prior[order] = cnt
        latest[order] = last + RESULT_LAG.total_seconds()

    if "pl_home" in keys:
        cols["pl_home"] = home.astype(float)
    if "pl_opp_allowed_l10" in keys and n:
        cols["pl_opp_allowed_l10"] = _opp_allowed(f, kick_s, stat)

    feats = pd.DataFrame(cols, index=f.index)
    feats["n_prior"] = n_prior
    feats["as_of"] = _utc(kick_s - FEATURE_LEAD.total_seconds()) if n else pd.Series([], dtype="datetime64[ns, UTC]")
    prov = pd.DataFrame({"latest_source": _utc(latest) if n else pd.Series([], dtype="datetime64[ns, UTC]")},
                        index=f.index)
    return feats, prov


def _opp_allowed(f: pd.DataFrame, kick_s: np.ndarray, stat: np.ndarray) -> np.ndarray:
    """Mean over the opponent's last 10 known prior games of the stat total allowed to all players against it."""
    out = np.full(len(f), np.nan)
    opp = f["opp_team_id"].astype(object).to_numpy()
    tbl = pd.DataFrame({"team": opp, "game_id": f["game_id"].astype(str).to_numpy(), "kick": kick_s,
                        "stat": stat})
    # a game with no known stat (the live path's synthetic unplayed rows) is not "0 allowed": leave it out
    tbl = tbl[tbl["team"].notna() & np.isfinite(tbl["stat"].to_numpy(dtype=float))]
    allowed = tbl.groupby(["team", "game_id"], sort=False).agg(kick=("kick", "min"), total=("stat", "sum"))
    allowed = allowed.reset_index().sort_values(["team", "kick", "game_id"], kind="stable")
    for team, g in allowed.groupby("team", sort=False):
        tk, tv = g["kick"].to_numpy(), g["total"].to_numpy(dtype=float)
        cs, cc = _cum(tv)
        rows = np.flatnonzero(opp == team)
        if len(rows) == 0:
            continue
        cnt = np.searchsorted(tk, kick_s[rows] - LAG_SECONDS, side="left")
        out[rows] = _window_mean(cs, cc, np.maximum(cnt - 10, 0), cnt, 5)
    return out


# ---------------------------------------------------------------------------
# prop lines
# ---------------------------------------------------------------------------

_HISTORY_SQL = text(
    "SELECT DISTINCT game_id, player_id, player_name FROM player_prop_history "
    "WHERE sport = :sport AND stat_type = :stat_type "
    "ORDER BY game_id, player_id, player_name"
)
# generational suffixes the Odds API and ESPN do not write consistently ("Marvin Bagley III" vs "Marvin Bagley")
NAME_SUFFIXES = frozenset({"jr", "sr", "ii", "iii", "iv"})


def fold_name(name) -> str:
    """Match key for names: accents stripped, lowercase, punctuation and a trailing Jr/Sr/II/III/IV dropped."""
    if not name:
        return ""
    s = unicodedata.normalize("NFKD", str(name))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = s.replace(".", "").replace("'", "").replace("’", "").replace(",", " ").replace("-", " ")
    parts = s.split()
    while len(parts) > 1 and parts[-1] in NAME_SUFFIXES:
        parts.pop()
    return " ".join(parts)


def _stored_ids(db, sport: str, stat: str) -> dict:
    """(game_id, folded player name) -> the player_id string the prop history stores (the Odds API name).

    When several stored spellings fold to the same name in one game ("P.J. Washington" and "PJ Washington"
    from different fetches), the first in sorted order is used, so the chosen line series is the same on
    every run of the same spec.
    """
    rows = db.execute(_HISTORY_SQL, {"sport": sport, "stat_type": PROP_STAT_TYPES[(sport, stat)]}).fetchall()
    out: dict = {}
    for g, pid, name in rows:   # sorted by the query
        out.setdefault((str(g), fold_name(name or pid)), str(pid))
    return out


def attach_prop_lines(db, rows: pd.DataFrame, sport: str, stat: str) -> pd.DataFrame:
    """Add `prop_line_asof` (feature-safe) and `prop_line_closing` (benchmark only) columns to `rows`.

    `rows` needs game_id, player_name and kickoff_utc (and player_key, when present, to tell players apart).
    Only games that have stored prop history are queried. A missing line stays NaN: nothing is synthesized from
    a later or closing quote (T-15.1-96). When two different players in one game fold to the same name (NFL
    "Josh Allen" QB and "Josh Allen" edge in a BUF-JAX game), the stored line cannot be told apart by name, so
    neither row gets a line; the count of such rows is `out.attrs["n_name_collisions"]`.
    """
    stat_type = PROP_STAT_TYPES[(sport, stat)]
    ids = _stored_ids(db, sport, stat)
    db.commit()  # X-1
    asof = np.full(len(rows), np.nan)
    closing = np.full(len(rows), np.nan)
    n_collisions = 0
    if ids:
        games = {g for g, _ in ids}
        gids = rows["game_id"].astype(str).to_numpy()
        folded = np.array([fold_name(n) for n in rows["player_name"]], dtype=object)
        who = rows["player_key"].astype(str).to_numpy() if "player_key" in rows else np.arange(len(rows))
        players_per_name = pd.Series(who).groupby([pd.Series(gids), pd.Series(folded)]).transform("nunique")
        ambiguous = (players_per_name > 1).to_numpy()
        for i, (gid, kick) in enumerate(zip(gids, rows["kickoff_utc"])):
            if gid not in games:
                continue
            pid = ids.get((gid, folded[i]))
            if pid is None:
                continue
            if ambiguous[i]:
                n_collisions += 1
                continue
            as_of = (pd.Timestamp(kick) - FEATURE_LEAD).to_pydatetime()
            a = line_asof(db, sport, gid, pid, stat_type, as_of)
            c = closing_line(db, sport, gid, pid, stat_type)
            if a is not None:
                asof[i] = float(a["line"])
            if c is not None:
                closing[i] = float(c["line"])
        db.commit()  # X-1
    out = rows.copy()
    out["prop_line_asof"] = asof
    out["prop_line_closing"] = closing
    out.attrs["n_name_collisions"] = n_collisions
    return out
