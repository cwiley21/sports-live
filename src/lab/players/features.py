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

# fixed column list: every allowlisted stat and usage column, plus the identity fields and optional NBA rollups
_LOAD_SQL = text(
    "SELECT p.espn_id AS player_key, p.name AS player_name, g.espn_id AS game_id, g.season AS season, "
    "g.week AS week, g.game_date AS game_date, pgs.team_id AS team_id, pgs.opponent_team_id AS opp_team_id, "
    "pgs.home_away AS home_away, pgs.did_not_play AS did_not_play, pgs.min AS min, pgs.pts AS pts, "
    "pgs.reb AS reb, pgs.ast AS ast, pgs.fg3m AS fg3m, pgs.pass_yds AS pass_yds, pgs.pass_att AS pass_att, "
    "pgs.rush_yds AS rush_yds, pgs.rush_att AS rush_att, pgs.rec AS rec, pgs.rec_tgts AS rec_tgts, "
    "pgs.rec_yds AS rec_yds, "
    "npg.minutes AS npg_minutes, npg.fga AS npg_fga, npg.fta AS npg_fta, npg.tov AS npg_tov, "
    "npg.team_min AS npg_team_min, npg.team_fga AS npg_team_fga, npg.team_fta AS npg_team_fta, "
    "npg.team_tov AS npg_team_tov, ntg.poss_game AS opp_poss, ntg.team_min AS opp_team_min "
    "FROM player_game_stats pgs JOIN games g ON g.id = pgs.game_id JOIN players p ON p.id = pgs.player_id "
    "LEFT JOIN nba_player_game npg ON g.sport = 'nba' AND npg.game_id = g.id AND npg.player_id = p.id "
    "LEFT JOIN nba_team_game ntg ON g.sport = 'nba' AND ntg.game_id = g.id AND ntg.team_id = pgs.opponent_team_id "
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
                "rush_yds", "rush_att", "rec", "rec_tgts", "rec_yds",
                "npg_minutes", "npg_fga", "npg_fta", "npg_tov", "npg_team_min", "npg_team_fga",
                "npg_team_fta", "npg_team_tov", "opp_poss", "opp_team_min"]
FRAME_COLUMNS = ["player_key", "player_name", "game_id", "season", "block", "kickoff_utc", "team_id",
                 "opp_team_id", "home", "stat", "usage"]
_EXTRA_NBA_COLUMNS = ["minutes", "usg_num", "usg_den", "opp_poss", "opp_team_min"]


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
        npg_min = pd.to_numeric(raw["npg_minutes"], errors="coerce")
        pgs_min = pd.to_numeric(raw["min"], errors="coerce")
        mins = npg_min.where(npg_min.notna(), pgs_min).astype(float)
        fga = pd.to_numeric(raw["npg_fga"], errors="coerce").to_numpy(dtype=float)
        fta = pd.to_numeric(raw["npg_fta"], errors="coerce").to_numpy(dtype=float)
        tov = pd.to_numeric(raw["npg_tov"], errors="coerce").to_numpy(dtype=float)
        tmin = pd.to_numeric(raw["npg_team_min"], errors="coerce").to_numpy(dtype=float)
        tfga = pd.to_numeric(raw["npg_team_fga"], errors="coerce").to_numpy(dtype=float)
        tfta = pd.to_numeric(raw["npg_team_fta"], errors="coerce").to_numpy(dtype=float)
        ttov = pd.to_numeric(raw["npg_team_tov"], errors="coerce").to_numpy(dtype=float)
        npg_m = npg_min.to_numpy(dtype=float)
        team_plays = tfga + 0.44 * tfta + ttov
        ok_usg = (np.isfinite(fga) & np.isfinite(fta) & np.isfinite(tov) & np.isfinite(npg_m)
                  & np.isfinite(tmin) & np.isfinite(team_plays) & (npg_m > 0) & (team_plays > 0))
        out["minutes"] = mins
        out["usg_num"] = np.where(ok_usg, (fga + 0.44 * fta + tov) * (tmin / 5.0), np.nan)
        out["usg_den"] = np.where(ok_usg, npg_m * team_plays, np.nan)
        out["opp_poss"] = pd.to_numeric(raw["opp_poss"], errors="coerce").astype(float)
        out["opp_team_min"] = pd.to_numeric(raw["opp_team_min"], errors="coerce").astype(float)
        cols = FRAME_COLUMNS + _EXTRA_NBA_COLUMNS
    else:
        out["block"] = raw["week"].fillna(0).astype(int)
        cols = FRAME_COLUMNS
    out = out[cols]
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


def _window_ratio(cs_n, cc_n, cs_d, a, b, need: int) -> np.ndarray:
    """Pooled ratio sum(num[a:b]) / sum(den[a:b]) where at least `need` valid pairs and sum(den) > 0."""
    n = cc_n[b] - cc_n[a]
    num = cs_n[b] - cs_n[a]
    den = cs_d[b] - cs_d[a]
    with np.errstate(invalid="ignore", divide="ignore"):
        ratio = num / np.where(den > 0, den, 1.0)
    return np.where((n >= need) & (den > 0), ratio, np.nan)


def _utc(seconds: np.ndarray) -> pd.Series:
    return pd.Series(pd.to_datetime(seconds, unit="s", utc=True))


def _eastern_day_ordinals(seconds: np.ndarray) -> np.ndarray:
    out = np.full(len(seconds), np.nan)
    ok = np.isfinite(seconds)
    if ok.any():
        dt = pd.DatetimeIndex(pd.to_datetime(seconds[ok], unit="s", utc=True)).tz_convert("America/New_York")
        days = (dt.tz_localize(None).normalize() - pd.Timestamp("1970-01-01")).days
        out[ok] = days.to_numpy(dtype=float)
    return out


def _col_array(f: pd.DataFrame, name: str, n: int) -> np.ndarray:
    if name in f.columns:
        return pd.to_numeric(f[name], errors="coerce").to_numpy(dtype=float)
    return np.full(n, np.nan)


def build_player_features(frame: pd.DataFrame, feature_keys: Iterable[str]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Features for every row of `frame` (one played player-game per row), without the prop line.

    `frame` needs player_key, game_id, season, kickoff_utc (aware UTC), opp_team_id, home, stat, usage.
    Optional NBA columns (`minutes`, `usg_num`, `usg_den`, `opp_poss`, `opp_team_min`, `team_id`) yield NaN
    safely when absent.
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
    minutes = _col_array(f, "minutes", n)
    usg_num = _col_array(f, "usg_num", n)
    usg_den = _col_array(f, "usg_den", n)
    season = f["season"].to_numpy(dtype=int) if n else np.zeros(0, dtype=int)
    home = f["home"].to_numpy(dtype=bool) if n else np.zeros(0, dtype=bool)
    game_ids = f["game_id"].astype(str).to_numpy() if n else np.zeros(0, dtype=str)

    cols = {k: np.full(n, np.nan) for k in keys}
    n_prior = np.zeros(n, dtype=int)
    latest = np.full(n, np.nan)
    last_player_kick = np.full(n, np.nan)
    need_mins = bool(keys & {"pl_min_l5", "pl_min_l10"})

    for idx in f.groupby("player_key", sort=False).indices.values():
        order = idx[np.lexsort((game_ids[idx], kick_s[idx]))]
        kk, st, us, se = kick_s[order], stat[order], usage[order], season[order]
        mi, un, ud = minutes[order], usg_num[order], usg_den[order]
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
        if need_mins:
            mcs, mcc = _cum(mi)
            if "pl_min_l5" in keys:
                cols["pl_min_l5"][order] = _window_mean(mcs, mcc, np.maximum(cnt - 5, 0), cnt, 3)
            if "pl_min_l10" in keys:
                cols["pl_min_l10"][order] = _window_mean(mcs, mcc, np.maximum(cnt - 10, 0), cnt, 5)
        if "pl_rate_per_min_l10" in keys:
            ok_r = np.isfinite(st) & np.isfinite(mi) & (mi > 0)
            rcs_n, rcc_n = _cum(np.where(ok_r, st, np.nan))
            rcs_d, _ = _cum(np.where(ok_r, mi, np.nan))
            cols["pl_rate_per_min_l10"][order] = _window_ratio(
                rcs_n, rcc_n, rcs_d, np.maximum(cnt - 10, 0), cnt, 5)
        if "pl_usg_l10" in keys:
            ok_u = np.isfinite(un) & np.isfinite(ud) & (ud > 0)
            ucs_n, ucc_n = _cum(np.where(ok_u, un, np.nan))
            ucs_d, _ = _cum(np.where(ok_u, ud, np.nan))
            cols["pl_usg_l10"][order] = _window_ratio(
                ucs_n, ucc_n, ucs_d, np.maximum(cnt - 10, 0), cnt, 5)
        has = cnt > 0
        last = np.where(has, kk[np.maximum(cnt - 1, 0)], np.nan)
        last_player_kick[order] = last
        if "pl_rest_days" in keys:
            cols["pl_rest_days"][order] = np.where(has, np.minimum((kk - last) / _DAY, REST_CAP), np.nan)
        n_prior[order] = cnt
        latest[order] = last + RESULT_LAG.total_seconds()

    if "pl_home" in keys:
        cols["pl_home"] = home.astype(float)
    if keys & {"pl_opp_allowed_l10", "pl_opp_pace_l10", "pl_opp_allowed_per100_l10"} and n:
        opp_vals, opp_last = _opp_windows(f, kick_s, stat)
        for k in ("pl_opp_allowed_l10", "pl_opp_pace_l10", "pl_opp_allowed_per100_l10"):
            if k in keys:
                cols[k] = opp_vals[k]
                valid_opp = np.isfinite(opp_vals[k]) & np.isfinite(opp_last)
                latest = np.where(valid_opp, np.fmax(latest, opp_last + RESULT_LAG.total_seconds()), latest)
    if "pl_b2b" in keys and n:
        prev_kick = _team_prev_kick(f, kick_s, stat, last_player_kick)
        cur_day = _eastern_day_ordinals(kick_s)
        prev_day = _eastern_day_ordinals(prev_kick)
        has_prev = np.isfinite(prev_day) & np.isfinite(cur_day)
        cols["pl_b2b"] = np.where(has_prev, np.where((cur_day - prev_day) == 1.0, 1.0, 0.0), np.nan)
        latest = np.where(has_prev, np.fmax(latest, prev_kick + RESULT_LAG.total_seconds()), latest)

    feats = pd.DataFrame(cols, index=f.index)
    feats["n_prior"] = n_prior
    feats["as_of"] = _utc(kick_s - FEATURE_LEAD.total_seconds()) if n else pd.Series([], dtype="datetime64[ns, UTC]")
    prov = pd.DataFrame({"latest_source": _utc(latest) if n else pd.Series([], dtype="datetime64[ns, UTC]")},
                        index=f.index)
    return feats, prov


def _team_prev_kick(f: pd.DataFrame, kick_s: np.ndarray, stat: np.ndarray,
                    fallback_kick: np.ndarray) -> np.ndarray:
    """Latest known team game start strictly before kick - LAG_SECONDS, falling back to player's prior game."""
    out = fallback_kick.copy()
    if "team_id" not in f.columns or not f["team_id"].notna().any():
        return out
    tids = f["team_id"].astype(object).to_numpy()
    tbl = pd.DataFrame({"team": tids, "game_id": f["game_id"].astype(str).to_numpy(),
                        "kick": kick_s, "stat": stat})
    tbl = tbl[tbl["team"].notna() & np.isfinite(tbl["stat"].to_numpy(dtype=float))]
    sched = tbl.groupby(["team", "game_id"], sort=False)["kick"].min().reset_index()
    sched = sched.sort_values(["team", "kick", "game_id"], kind="stable")
    for team, g in sched.groupby("team", sort=False):
        tk = g["kick"].to_numpy(dtype=float)
        rows = np.flatnonzero(tids == team)
        if len(rows) == 0:
            continue
        cnt = np.searchsorted(tk, kick_s[rows] - LAG_SECONDS, side="left")
        has = cnt > 0
        out[rows] = np.where(has, tk[np.maximum(cnt - 1, 0)], np.nan)
    return out


def _opp_windows(f: pd.DataFrame, kick_s: np.ndarray, stat: np.ndarray) -> tuple[dict[str, np.ndarray], np.ndarray]:
    """Opponent L10 total allowed, pace (poss/48m) and stat allowed per 100 possessions."""
    n = len(f)
    out = {
        "pl_opp_allowed_l10": np.full(n, np.nan),
        "pl_opp_pace_l10": np.full(n, np.nan),
        "pl_opp_allowed_per100_l10": np.full(n, np.nan),
    }
    opp_last = np.full(n, np.nan)
    opp = f["opp_team_id"].astype(object).to_numpy()
    opp_poss = _col_array(f, "opp_poss", n)
    opp_tmin = _col_array(f, "opp_team_min", n)
    tbl = pd.DataFrame({
        "team": opp, "game_id": f["game_id"].astype(str).to_numpy(), "kick": kick_s,
        "stat": stat, "opp_poss": opp_poss, "opp_tmin": opp_tmin,
    })
    # a game with no known stat (the live path's synthetic unplayed rows) is not "0 allowed": leave it out
    tbl = tbl[tbl["team"].notna() & np.isfinite(tbl["stat"].to_numpy(dtype=float))]
    allowed = tbl.groupby(["team", "game_id"], sort=False).agg(
        kick=("kick", "min"), total=("stat", "sum"),
        opp_poss=("opp_poss", "first"), opp_tmin=("opp_tmin", "first"),
    ).reset_index().sort_values(["team", "kick", "game_id"], kind="stable")
    for team, g in allowed.groupby("team", sort=False):
        tk = g["kick"].to_numpy(dtype=float)
        tv = g["total"].to_numpy(dtype=float)
        tp = g["opp_poss"].to_numpy(dtype=float)
        tm = g["opp_tmin"].to_numpy(dtype=float)
        rows = np.flatnonzero(opp == team)
        if len(rows) == 0:
            continue
        cnt = np.searchsorted(tk, kick_s[rows] - LAG_SECONDS, side="left")
        a = np.maximum(cnt - 10, 0)
        cs_tot, cc_tot = _cum(tv)
        out["pl_opp_allowed_l10"][rows] = _window_mean(cs_tot, cc_tot, a, cnt, 5)
        ok_pace = np.isfinite(tp) & (tp > 0) & np.isfinite(tm) & (tm > 0)
        if ok_pace.any():
            pcs_n, pcc_n = _cum(np.where(ok_pace, tp, np.nan))
            pcs_d, _ = _cum(np.where(ok_pace, tm, np.nan))
            out["pl_opp_pace_l10"][rows] = 240.0 * _window_ratio(pcs_n, pcc_n, pcs_d, a, cnt, 5)
        ok_p100 = np.isfinite(tv) & np.isfinite(tp) & (tp > 0)
        if ok_p100.any():
            acs_n, acc_n = _cum(np.where(ok_p100, tv, np.nan))
            acs_d, _ = _cum(np.where(ok_p100, tp, np.nan))
            out["pl_opp_allowed_per100_l10"][rows] = 100.0 * _window_ratio(acs_n, acc_n, acs_d, a, cnt, 5)
        has = cnt > 0
        opp_last[rows] = np.where(has, tk[np.maximum(cnt - 1, 0)], np.nan)
    return out, opp_last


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
