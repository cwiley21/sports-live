"""NFL feature families, as pure pandas functions over frames that build.py has already loaded.

Every family returns `(values, provenance)`, both indexed by `game_id` (the target games):
  values      one float column per feature key (NaN when the feature is unknown at as_of)
  provenance  one timestamp column per key: the LATEST source timestamp the value depends on
              (a prior game's kickoff, a forecast's available_at, an odds snapshot's fetched_at).
              NaT where there is no source timestamp (schedule facts) or the value is NaN.

The as-of contract (R-07). `targets` carries `as_of = kickoff_utc - lead_minutes` for each game. A family
may only touch source rows that were knowable strictly before that instant, and the provenance proves it:
tests/lab/test_leakage_asof.py asserts provenance < as_of for every feature and every game.

Learner note (as-of joins). "The last row of this team's history strictly before time T" is a classic
as-of join. In pandas it is `merge_asof(..., direction="backward", allow_exact_matches=False)`; in SQL it
is a window frame that ends one row early. We use it everywhere a feature looks at a team's past, so a
game can never see itself or anything after it.

Team codes. nflverse writes LA/LAR and WAS/WSH (and SD/OAK/STL for moved franchises) in different tables
(research Pitfall 10). `canon_team` applies the same normalisation the parser uses (`normalise_abbr` plus
the historical aliases) to BOTH sides of every comparison, so a team is one team across tables and seasons.
"""
from __future__ import annotations

import math
from bisect import bisect_left
from datetime import datetime, timezone
from typing import Any, Optional

import numpy as np
import pandas as pd

from src.lab.availability import RESULT_LAG, training_bound
from src.lab.baselines.elo import ELO_HFA, compute_elo
from src.lab.baselines.market import no_vig_home
from src.lab.pregame.catalog import CATALOG
from src.lab.ratings.points_total import project_total
from src.lab.ratings.ridge_unit import expected_epa, project_game
from src.lab.venues import get_venue, haversine_miles, is_weather_exposed, tz_shift_hours
from src.nflverse.teams import HISTORICAL_ALIASES, normalise_abbr

TS_DTYPE = "datetime64[us, UTC]"
ROLL_WINDOW = 5
ROLL_MIN_GAMES = 3
OFFSEASON_REST_DAYS = 7.0  # rest assigned when a team's previous game was in an earlier season
WEATHER_LABEL_RANK = {"T-3h": 0, "T-24h": 1}

ELO_KEYS = ("elo_diff",)
RATING_KEYS = ("matchup_margin_pred", "matchup_pass_epa_diff", "matchup_rush_epa_diff")
POINTS_RATING_KEYS = ("points_total_pred",)
# (key, side, num_col, den_col, window, agg)
_ROLLING_SPECS: tuple[tuple[str, str, str, str, int, str], ...] = (
    ("roll_off_epa_l5_diff", "off", "sum_epa", "n_epa", 5, "diff"),
    ("roll_def_epa_l5_diff", "def", "sum_epa", "n_epa", 5, "diff"),
    ("roll_off_epa_l10_diff", "off", "sum_epa", "n_epa", 10, "diff"),
    ("roll_def_epa_l10_diff", "def", "sum_epa", "n_epa", 10, "diff"),
    ("roll_off_epa_l5_sum", "off", "sum_epa", "n_epa", 5, "sum"),
    ("roll_def_epa_l5_sum", "def", "sum_epa", "n_epa", 5, "sum"),
    ("roll_off_epa_l10_sum", "off", "sum_epa", "n_epa", 10, "sum"),
    ("roll_def_epa_l10_sum", "def", "sum_epa", "n_epa", 10, "sum"),
    ("roll_off_succ_l5_diff", "off", "sum_succ", "n_succ", 5, "diff"),
    ("roll_def_succ_l5_diff", "def", "sum_succ", "n_succ", 5, "diff"),
    ("roll_off_succ_l10_diff", "off", "sum_succ", "n_succ", 10, "diff"),
    ("roll_def_succ_l10_diff", "def", "sum_succ", "n_succ", 10, "diff"),
    ("roll_off_succ_l5_sum", "off", "sum_succ", "n_succ", 5, "sum"),
    ("roll_def_succ_l5_sum", "def", "sum_succ", "n_succ", 5, "sum"),
    ("roll_off_succ_l10_sum", "off", "sum_succ", "n_succ", 10, "sum"),
    ("roll_def_succ_l10_sum", "def", "sum_succ", "n_succ", 10, "sum"),
    ("roll_off_npace_l5_diff", "off", "npace_sec", "npace_n", 5, "diff"),
    ("roll_off_npace_l10_diff", "off", "npace_sec", "npace_n", 10, "diff"),
    ("roll_off_npace_l5_sum", "off", "npace_sec", "npace_n", 5, "sum"),
    ("roll_off_npace_l10_sum", "off", "npace_sec", "npace_n", 10, "sum"),
    ("roll_off_pace_l5_sum", "off", "pace_sec", "pace_n", 5, "sum"),
    ("roll_off_pace_l10_sum", "off", "pace_sec", "pace_n", 10, "sum"),
    ("roll_off_plays_l5_diff", "off", "plays", "_one", 5, "diff"),
    ("roll_off_plays_l5_sum", "off", "plays", "_one", 5, "sum"),
    ("roll_off_plays_l10_sum", "off", "plays", "_one", 10, "sum"),
    ("roll_def_plays_l5_sum", "def", "plays", "_one", 5, "sum"),
    ("roll_def_plays_l10_sum", "def", "plays", "_one", 10, "sum"),
    ("roll_off_expl_l5_diff", "off", "expl", "plays", 5, "diff"),
    ("roll_def_expl_l5_diff", "def", "expl", "plays", 5, "diff"),
    ("roll_off_expl_l10_diff", "off", "expl", "plays", 10, "diff"),
    ("roll_def_expl_l10_diff", "def", "expl", "plays", 10, "diff"),
    ("roll_off_expl_l5_sum", "off", "expl", "plays", 5, "sum"),
    ("roll_def_expl_l5_sum", "def", "expl", "plays", 5, "sum"),
    ("roll_off_expl_l10_sum", "off", "expl", "plays", 10, "sum"),
    ("roll_def_expl_l10_sum", "def", "expl", "plays", 10, "sum"),
    ("roll_off_rz_td_l5_diff", "off", "rz_td", "rz_trips", 5, "diff"),
    ("roll_def_rz_td_l5_diff", "def", "rz_td", "rz_trips", 5, "diff"),
    ("roll_off_rz_td_l10_diff", "off", "rz_td", "rz_trips", 10, "diff"),
    ("roll_def_rz_td_l10_diff", "def", "rz_td", "rz_trips", 10, "diff"),
    ("roll_off_rz_td_l5_sum", "off", "rz_td", "rz_trips", 5, "sum"),
    ("roll_def_rz_td_l5_sum", "def", "rz_td", "rz_trips", 5, "sum"),
    ("roll_off_rz_td_l10_sum", "off", "rz_td", "rz_trips", 10, "sum"),
    ("roll_def_rz_td_l10_sum", "def", "rz_td", "rz_trips", 10, "sum"),
    ("roll_off_pass_oe_l5_diff", "off", "sum_pass_oe", "n_pass_oe", 5, "diff"),
    ("roll_off_pass_oe_l10_diff", "off", "sum_pass_oe", "n_pass_oe", 10, "diff"),
    ("roll_off_pass_oe_l5_sum", "off", "sum_pass_oe", "n_pass_oe", 5, "sum"),
    ("roll_off_pass_oe_l10_sum", "off", "sum_pass_oe", "n_pass_oe", 10, "sum"),
    ("roll_off_sack_rate_l5_diff", "off", "sacks", "sack_d", 5, "diff"),
    ("roll_def_sack_rate_l5_diff", "def", "sacks", "sack_d", 5, "diff"),
    ("roll_off_sack_rate_l10_diff", "off", "sacks", "sack_d", 10, "diff"),
    ("roll_def_sack_rate_l10_diff", "def", "sacks", "sack_d", 10, "diff"),
    ("roll_off_sack_rate_l5_sum", "off", "sacks", "sack_d", 5, "sum"),
    ("roll_def_sack_rate_l5_sum", "def", "sacks", "sack_d", 5, "sum"),
    ("roll_off_sack_rate_l10_sum", "off", "sacks", "sack_d", 10, "sum"),
    ("roll_def_sack_rate_l10_sum", "def", "sacks", "sack_d", 10, "sum"),
    ("roll_to_margin_l5_diff", "off", "_to_margin", "_one", 5, "diff"),
    ("roll_to_margin_l10_diff", "off", "_to_margin", "_one", 10, "diff"),
    ("roll_off_to_rate_l5_sum", "off", "turnovers", "plays", 5, "sum"),
    ("roll_def_to_rate_l5_sum", "def", "turnovers", "plays", 5, "sum"),
    ("roll_off_to_rate_l10_sum", "off", "turnovers", "plays", 10, "sum"),
    ("roll_def_to_rate_l10_sum", "def", "turnovers", "plays", 10, "sum"),
)
ROLLING_KEYS = tuple(spec[0] for spec in _ROLLING_SPECS)
SCHEDULE_KEYS = ("rest_diff", "rest_sum", "div_game", "travel_miles_away", "tz_shift_away_hours",
                 "home_streak_home", "away_streak_road")
WEATHER_KEYS = ("wx_temp_f", "wx_wind_mph", "wx_precip_prob", "wx_indoor")
MARKET_KEYS = ("opening_home_no_vig",)
AVAIL_KEYS = ("avail_out_diff", "avail_dq_diff", "avail_qb_out_diff")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def canon_team(code: Any) -> Optional[str]:
    """One code per franchise: the parser's normalisation (LA->LAR, WAS->WSH, SD->LAC, OAK->LV, STL->LAR)."""
    if code is None or (isinstance(code, float) and math.isnan(code)):
        return None
    normal = normalise_abbr(str(code))
    return HISTORICAL_ALIASES.get(normal, normal)


def aware_utc(value: datetime) -> datetime:
    """A tz-aware UTC datetime. Naive values are UTC by the project convention (e.g. game_odds_history)."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def as_utc(values: Any) -> pd.Series:
    """Series of tz-aware UTC timestamps (one fixed unit so merge_asof never sees mixed dtypes).

    Naive input is labelled UTC (`tz_localize`), never shifted: `GameOddsHistory.fetched_at` is stored
    naive but is UTC, and comparing it with a tz-aware as_of would otherwise raise TypeError.
    """
    series = values if isinstance(values, pd.Series) else pd.Series(values)
    if series.empty:
        return pd.Series(pd.DatetimeIndex([], tz="UTC"), index=series.index).astype(TS_DTYPE)
    series = pd.to_datetime(series)
    if series.dt.tz is None:
        series = series.dt.tz_localize(timezone.utc)
    else:
        series = series.dt.tz_convert(timezone.utc)
    return series.astype(TS_DTYPE)


def _floats(index: pd.Index, columns) -> pd.DataFrame:
    return pd.DataFrame(np.nan, index=index, columns=list(columns), dtype="float64")


def _stamps(index: pd.Index, columns) -> pd.DataFrame:
    out = pd.DataFrame(index=index)
    for col in columns:
        out[col] = pd.Series(pd.NaT, index=index, dtype=TS_DTYPE)
    return out


def _latest(a: pd.Series, b: pd.Series) -> pd.Series:
    """Elementwise later of two timestamp series (NaT if both are NaT)."""
    return pd.concat([a, b], axis=1).max(axis=1).astype(TS_DTYPE)


def prepare_games(raw: pd.DataFrame) -> pd.DataFrame:
    """Normalise the loaded schedule: canonical team codes, UTC times, `kick`, `day`, `completed`.

    `kick` is the ordering time of a game: `kickoff_utc`, falling back to midnight UTC of `gameday` when
    no kickoff is stored. Games are ordered by `kick`, never by game_date or game_id, so a postponed game
    sorts where it was really played. `completed` means both scores are stored.
    """
    g = raw.copy()
    g["home_team"] = g["home_team"].map(canon_team)
    g["away_team"] = g["away_team"].map(canon_team)
    g["kickoff_utc"] = as_utc(g["kickoff_utc"])
    gameday = as_utc(g["gameday"])
    g["kick"] = g["kickoff_utc"].fillna(gameday)
    g["day"] = gameday.fillna(g["kick"]).dt.floor("D")
    g["completed"] = g["home_score"].notna() & g["away_score"].notna()
    return g.sort_values(["season", "kick", "game_id"], kind="stable").reset_index(drop=True)


def _asof_prior(left: pd.DataFrame, right: pd.DataFrame, right_time: str) -> pd.DataFrame:
    """For each left row, the latest right row of the same team whose `right_time` is strictly < as_of."""
    left = left.sort_values("as_of", kind="stable")
    right = right.sort_values(right_time, kind="stable")
    merged = pd.merge_asof(left, right, left_on="as_of", right_on=right_time, by="team",
                           direction="backward", allow_exact_matches=False)
    return merged.set_index("game_id")


# ---------------------------------------------------------------------------
# Elo family
# ---------------------------------------------------------------------------

def elo_family(games: pd.DataFrame, targets: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """`elo_diff` = home pre-game rating - away pre-game rating + home-field points.

    `compute_elo` records each game's PRE-game ratings before applying its result, and `games` is ordered
    by kickoff (see prepare_games), so only games earlier in that order enter. Plan 05's `elo_diff(pre)`
    leaves out home field; the research feature includes it, so ELO_HFA is added here, explicitly.

    As-of availability (CR-01). Kickoff order is not enough: a game that kicked off before the target's
    as_of may still be in progress at as_of, so its score is not known yet. A team's rating moves only with
    that team's own games, so a target needs a recomputation only when one of its two teams has a scored
    earlier game with `kickoff + RESULT_LAG >= as_of`; then Elo is replayed with those in-flight games
    unscored. Every other game's result is unaffected, because a rating reaches the target only through its
    teams' own earlier games, and any game after an in-flight one is itself in flight.

    Provenance: the kickoff of the latest AVAILABLE scored game of either team, always before as_of.
    """
    rows = []
    for r in games.itertuples(index=False):
        rows.append({
            "game_id": r.game_id, "season": int(r.season), "home_team": r.home_team, "away_team": r.away_team,
            "home_score": None if pd.isna(r.home_score) else int(r.home_score),
            "away_score": None if pd.isna(r.away_score) else int(r.away_score),
        })
    pre = compute_elo(rows)
    kicks = list(games["kick"])
    position = {row["game_id"]: i for i, row in enumerate(rows)}
    scored_by_team: dict[str, list[int]] = {}  # positions of each team's scored games, ascending
    for i, row in enumerate(rows):
        if row["home_score"] is not None and row["away_score"] is not None:
            for team in (row["home_team"], row["away_team"]):
                scored_by_team.setdefault(team, []).append(i)

    values = _floats(targets.index, ELO_KEYS)
    stamps = _stamps(targets.index, ELO_KEYS)
    for game_id, as_of in zip(targets.index, targets["as_of"]):
        i = position.get(game_id)
        if i is None or game_id not in pre:
            continue
        in_flight: set[int] = set()
        newest: Optional[pd.Timestamp] = None
        for team in (rows[i]["home_team"], rows[i]["away_team"]):
            earlier = scored_by_team.get(team, [])
            for j in reversed(earlier[:bisect_left(earlier, i)]):
                if kicks[j] + RESULT_LAG >= as_of:
                    in_flight.add(j)  # kicked off earlier but not finished by as_of
                    continue
                if newest is None or kicks[j] > newest:
                    newest = kicks[j]
                break
        p = pre[game_id]
        if in_flight:
            replay = [dict(r, home_score=None, away_score=None) if j in in_flight else r
                      for j, r in enumerate(rows[:i + 1])]
            p = compute_elo(replay)[game_id]
        values.at[game_id, "elo_diff"] = p.home_pre - p.away_pre + ELO_HFA
        if newest is not None:
            stamps.at[game_id, "elo_diff"] = newest
    return values, stamps


# ---------------------------------------------------------------------------
# Ratings family
# ---------------------------------------------------------------------------

def _newest_before_lookup(games: pd.DataFrame):
    done = games.loc[games["completed"] & games["kick"].notna(), "kick"].sort_values().reset_index(drop=True)
    done_np = done.dt.tz_convert(None).to_numpy() if len(done) else np.array([], dtype="datetime64[us]")
    cache: dict[tuple[int, int], Optional[pd.Timestamp]] = {}

    def newest_before(key, fit) -> Optional[pd.Timestamp]:
        if key not in cache:
            cutoff = np.datetime64(training_bound(pd.Timestamp(fit.cutoff_utc)).tz_convert(None), "us")
            pos = int(np.searchsorted(done_np, cutoff, side="left"))
            cache[key] = done.iloc[pos - 1] if pos > 0 else None
        return cache[key]

    return newest_before


def ratings_family(games: pd.DataFrame, targets: pd.DataFrame, fits: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Matchup features from the stored weekly fit of each game's own (season, week).

    `fits` maps (season, week) -> RatingFitResult (a fit trained only on games before that week's first
    kickoff; plan 06). No stored fit means NaN. The two EPA diffs are expected EPA per play for the home
    offense against the away defense (with the home term) minus the reverse, one value per unit.

    Provenance: the kickoff of the latest completed game before the fit's training bound, i.e. the newest
    data the fit could have seen. The fit is trained on games that kicked off before the week's first kickoff
    minus the longest feature lead and the result lag (`training_bound`), so every result in it is known by
    the as_of of the week's earliest game and the stamp is always before every target's as_of.
    """
    values = _floats(targets.index, RATING_KEYS)
    stamps = _stamps(targets.index, RATING_KEYS)
    newest_before = _newest_before_lookup(games)

    for t in targets.itertuples():
        key = (int(t.season), int(t.week)) if not pd.isna(t.week) else None
        fit = fits.get(key) if key else None
        if fit is None:
            continue
        proj = project_game(fit, t.home_team, t.away_team)
        if proj is None:
            continue
        values.at[t.Index, "matchup_margin_pred"] = proj["margin_hat"]
        for unit, col in (("pass", "matchup_pass_epa_diff"), ("rush", "matchup_rush_epa_diff")):
            values.at[t.Index, col] = (
                expected_epa(fit, unit, t.home_team, t.away_team, True)
                - expected_epa(fit, unit, t.away_team, t.home_team, False))
        newest = newest_before(key, fit)
        if newest is not None:
            for col in RATING_KEYS:
                stamps.at[t.Index, col] = newest
    return values, stamps


def points_total_family(games: pd.DataFrame, targets: pd.DataFrame, fits: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Projected combined total points from `rating_fits.params_json['total_points']` (NaN if unpopulated)."""
    values = _floats(targets.index, POINTS_RATING_KEYS)
    stamps = _stamps(targets.index, POINTS_RATING_KEYS)
    newest_before = _newest_before_lookup(games)

    for t in targets.itertuples():
        key = (int(t.season), int(t.week)) if not pd.isna(t.week) else None
        fit = fits.get(key) if key else None
        if fit is None or not getattr(fit, "total_points", None):
            continue
        proj = project_total(fit.total_points, t.home_team, t.away_team)
        if proj is None:
            continue
        values.at[t.Index, "points_total_pred"] = proj["total"]
        newest = newest_before(key, fit)
        if newest is not None:
            stamps.at[t.Index, "points_total_pred"] = newest
    return values, stamps


# ---------------------------------------------------------------------------
# Rolling family
# ---------------------------------------------------------------------------

def _rolling_side(
    tg: pd.DataFrame, sides: pd.DataFrame, side: str, num_col: str, den_col: str, window: int,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Denominator-weighted ratio over a team's previous `window` completed games, for one side (off or def)."""
    part = tg[tg["side"] == side].sort_values(["team", "kick", "game_id"], kind="stable")
    num = pd.to_numeric(part[num_col], errors="coerce")
    den = pd.to_numeric(part[den_col], errors="coerce")
    valid = num.notna() & den.notna()
    part = part.assign(_num=num.where(valid), _den=den.where(valid))
    grouped = part.groupby("team", sort=False)
    # Window of at most `window` games that ENDS at each completed game (inclusive); fewer than ROLL_MIN_GAMES
    # valid rows gives NaN. The current game is never in its own window because the as-of join reads the last
    # completed game strictly before as_of (with kick + RESULT_LAG < as_of).
    roll_sum = grouped["_num"].rolling(window, min_periods=ROLL_MIN_GAMES).sum()
    roll_n = grouped["_den"].rolling(window, min_periods=ROLL_MIN_GAMES).sum()
    part = part.assign(
        roll_sum=roll_sum.reset_index(level=0, drop=True),
        roll_n=roll_n.reset_index(level=0, drop=True),
    )
    part["ratio"] = np.where((part["roll_n"] > 0) & part["roll_sum"].notna(), part["roll_sum"] / part["roll_n"], np.nan)
    right = part[["team", "kick", "ratio"]].rename(columns={"kick": "src_kick"})
    # a source game counts once its result is known (kickoff + RESULT_LAG), not merely once it has kicked off
    right["avail"] = (right["src_kick"] + RESULT_LAG).astype(TS_DTYPE)
    merged = _asof_prior(sides[["game_id", "team", "as_of", "role"]], right, "avail")
    merged = merged.reset_index()
    ratio = merged.pivot(index="game_id", columns="role", values="ratio")
    stamp = merged.pivot(index="game_id", columns="role", values="src_kick")
    return ratio, stamp


def rolling_family(
    games: pd.DataFrame, team_game: pd.DataFrame, targets: pd.DataFrame, *, wanted: Optional[set[str]] = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Rolling team-game efficiency, pace, volume, sack, red-zone and turnover features (diffs and sums).

    Source games for a target are that team's COMPLETED games (both scores stored, team-game rows present)
    whose result is known at as_of (`kick + RESULT_LAG < as_of`, so a game still in progress at as_of is
    excluded), ordered by kick, carried across seasons. At least three prior games are required, else NaN.
    The target game's own row is never read, and a target without a team-game row still gets values.
    """
    specs = _ROLLING_SPECS if wanted is None else tuple(s for s in _ROLLING_SPECS if s[0] in wanted)
    keys = [s[0] for s in specs]
    values = _floats(targets.index, keys)
    stamps = _stamps(targets.index, keys)
    if team_game.empty or targets.empty or not specs:
        return values, stamps

    info = games.set_index("game_id")[["kick", "completed"]]
    tg = team_game.copy()
    tg["team"] = tg["team"].map(canon_team)  # team-game codes meet game codes through the same helper
    tg = tg.join(info, on="game_id")
    tg = tg[tg["completed"].fillna(False).astype(bool)].dropna(subset=["kick", "team"])
    tg = tg.drop_duplicates(["game_id", "team", "side"])
    if tg.empty:
        return values, stamps
    tg["_one"] = 1.0
    if any(num_col == "_to_margin" for _, _, num_col, _, _, _ in specs):
        def_to = (tg[tg["side"] == "def"][["game_id", "team", "turnovers"]]
                  .rename(columns={"turnovers": "_def_turnovers"}))
        tg = tg.merge(def_to, on=["game_id", "team"], how="left")
        off_to = pd.to_numeric(tg["turnovers"], errors="coerce")
        d_to = pd.to_numeric(tg["_def_turnovers"], errors="coerce")
        tg["_to_margin"] = np.where((tg["side"] == "off") & off_to.notna() & d_to.notna(), d_to - off_to, np.nan)

    home = pd.DataFrame({"game_id": targets.index, "team": targets["home_team"].to_numpy(),
                         "as_of": targets["as_of"].to_numpy(), "role": "home"})
    away = pd.DataFrame({"game_id": targets.index, "team": targets["away_team"].to_numpy(),
                         "as_of": targets["as_of"].to_numpy(), "role": "away"})
    sides = pd.concat([home, away], ignore_index=True)
    sides["as_of"] = as_utc(sides["as_of"])

    cache: dict[tuple[str, str, str, int], tuple[pd.DataFrame, pd.DataFrame]] = {}
    for key, side, num_col, den_col, window, agg in specs:
        ckey = (side, num_col, den_col, window)
        if ckey not in cache:
            cache[ckey] = _rolling_side(tg, sides, side, num_col, den_col, window)
        ratio, stamp = cache[ckey]
        val = (ratio["home"] - ratio["away"] if agg == "diff" else ratio["home"] + ratio["away"]).reindex(targets.index)
        values[key] = val
        latest = _latest(stamp["home"].astype(TS_DTYPE), stamp["away"].astype(TS_DTYPE)).reindex(targets.index)
        stamps[key] = latest.where(val.notna())
    return values, stamps


# ---------------------------------------------------------------------------
# Schedule family
# ---------------------------------------------------------------------------

def _streaks(long: pd.DataFrame) -> pd.DataFrame:
    """Add `home_streak` / `road_streak`: consecutive home (road) games ending at each row, within a season."""
    long = long.sort_values(["team", "kick"], kind="stable").reset_index(drop=True)
    by_season = long.groupby(["team", "season"], sort=False)["is_home"]
    new_run = long["is_home"] != by_season.shift()
    run = new_run.groupby([long["team"], long["season"]], sort=False).cumsum()
    streak = long.groupby([long["team"], long["season"], run], sort=False).cumcount() + 1
    long["home_streak"] = np.where(long["is_home"], streak, 0)
    long["road_streak"] = np.where(long["is_home"], 0, streak)
    return long


def schedule_family(games: pd.DataFrame, targets: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Rest, travel, time-zone shift and home/road streaks, derived from stored games only (D-04).

    Source games for each team are its completed games with `kick < as_of`, ordered by kick; the previous
    game is the latest of them. Rest uses the calendar-day gap between `gameday` values (Sunday to Thursday
    is 4); a previous game in an earlier season gives the neutral 7 days. Travel runs from the away team's
    previous venue (the last game of the prior season for week 1) to this venue; an unknown venue gives NaN.
    Streaks count back within the season only.
    """
    values = _floats(targets.index, SCHEDULE_KEYS)
    stamps = _stamps(targets.index, SCHEDULE_KEYS)
    values["div_game"] = pd.to_numeric(targets["div_game"], errors="coerce").astype("float64")
    if targets.empty:
        return values, stamps

    done = games[games["completed"] & games["kick"].notna()]
    home_rows = done.assign(team=done["home_team"], is_home=True)
    away_rows = done.assign(team=done["away_team"], is_home=False)
    long = pd.concat([home_rows, away_rows], ignore_index=True)
    long = long[["team", "season", "kick", "day", "stadium_id", "is_home"]].dropna(subset=["team"])
    long = _streaks(long)
    right = long.rename(columns={"kick": "prev_kick", "season": "prev_season", "day": "prev_day",
                                 "stadium_id": "prev_stadium"})

    def previous(role: str) -> pd.DataFrame:
        left = pd.DataFrame({
            "game_id": targets.index, "team": targets[f"{role}_team"].to_numpy(),
            "as_of": as_utc(targets["as_of"]).to_numpy(),
        })
        merged = _asof_prior(left, right, "prev_kick")
        return merged.reindex(targets.index)

    prev_home, prev_away = previous("home"), previous("away")

    def rest(prev: pd.DataFrame) -> pd.Series:
        gap = (targets["day"] - prev["prev_day"]).dt.days.astype("float64")
        return gap.where(prev["prev_season"] == targets["season"], OFFSEASON_REST_DAYS).where(
            prev["prev_kick"].notna())

    rest_home, rest_away = rest(prev_home), rest(prev_away)
    rest_stamp = _latest(prev_home["prev_kick"], prev_away["prev_kick"])
    values["rest_diff"] = rest_home - rest_away
    stamps["rest_diff"] = rest_stamp.where(values["rest_diff"].notna())
    values["rest_sum"] = rest_home + rest_away
    stamps["rest_sum"] = rest_stamp.where(values["rest_sum"].notna())

    same_home = (prev_home["prev_season"] == targets["season"]) & prev_home["prev_kick"].notna()
    same_away = (prev_away["prev_season"] == targets["season"]) & prev_away["prev_kick"].notna()
    values["home_streak_home"] = prev_home["home_streak"].where(same_home, 0).astype("float64")
    values["away_streak_road"] = prev_away["road_streak"].where(same_away, 0).astype("float64")
    stamps["home_streak_home"] = prev_home["prev_kick"]
    stamps["away_streak_road"] = prev_away["prev_kick"]

    for game_id, kickoff, stadium, prev_stadium, prev_kick in zip(
            targets.index, targets["kickoff_utc"], targets["stadium_id"],
            prev_away["prev_stadium"], prev_away["prev_kick"]):
        here, there = get_venue(stadium), get_venue(prev_stadium)
        if here is None or there is None or pd.isna(prev_kick):
            continue
        values.at[game_id, "travel_miles_away"] = haversine_miles(there.lat, there.lon, here.lat, here.lon)
        values.at[game_id, "tz_shift_away_hours"] = tz_shift_hours(there.tz, here.tz, kickoff.to_pydatetime())
        stamps.at[game_id, "travel_miles_away"] = prev_kick
        stamps.at[game_id, "tz_shift_away_hours"] = prev_kick
    return values, stamps


# ---------------------------------------------------------------------------
# Weather family
# ---------------------------------------------------------------------------

def weather_family(targets: pd.DataFrame, forecasts: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Forecast weather for exposed games, from rows whose `available_at` is strictly before as_of.

    Observed game-day weather is never read (R-04). Indoor games (dome, closed roof, or a retractable venue
    with no schedule roof) get `wx_indoor = 1` and NaN weather; seasons before the catalog's `min_season`
    get NaN everywhere. Prefer T-3h over T-24h. Historical stitched forecasts lack a verified issue time, so only
    captured rows count: a backtest has weather only for games captured live, and the rest are NaN.
    """
    values = _floats(targets.index, WEATHER_KEYS)
    stamps = _stamps(targets.index, WEATHER_KEYS)
    min_season = CATALOG["wx_temp_f"].min_season or 0

    by_game: dict[str, list] = {}
    if not forecasts.empty:
        frame = forecasts.assign(available_at=as_utc(forecasts["available_at"]))
        for row in frame.itertuples(index=False):
            if row.lead_label in WEATHER_LABEL_RANK:
                by_game.setdefault(row.game_id, []).append(row)

    for t in targets.itertuples():
        if int(t.season) < min_season:
            continue
        roof = (t.roof or "").strip() if isinstance(t.roof, str) else ""
        venue = get_venue(t.stadium_id if isinstance(t.stadium_id, str) else None)
        if not roof and venue is None:
            continue  # nothing says whether the roof is open: do not guess
        exposed = is_weather_exposed(roof or None, venue.roof_default if venue else "")
        values.at[t.Index, "wx_indoor"] = 0.0 if exposed else 1.0
        if not exposed:
            continue
        usable = [r for r in by_game.get(t.Index, []) if r.available_at < t.as_of]
        if not usable:
            continue
        best = min(usable, key=lambda r: (WEATHER_LABEL_RANK[r.lead_label], -r.available_at.value))
        for col, raw in (("wx_temp_f", best.temp_f), ("wx_wind_mph", best.wind_mph),
                         ("wx_precip_prob", best.precip_prob)):
            if raw is not None and not pd.isna(raw):
                values.at[t.Index, col] = float(raw)
                stamps.at[t.Index, col] = best.available_at
    return values, stamps


# ---------------------------------------------------------------------------
# Market family (blended variant only)
# ---------------------------------------------------------------------------

def market_family(targets: pd.DataFrame, odds: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """`opening_home_no_vig`: the FIRST stored odds snapshot (not the latest) taken before as_of.

    `odds` holds game_odds_history rows for NFL games (game_id is the ESPN id). `fetched_at` is stored as
    NAIVE UTC, so it is labelled UTC via `as_utc` before any comparison with the tz-aware as_of.
    Snapshots without a usable moneyline pair are skipped. Closing or current odds are never read.
    """
    values = _floats(targets.index, MARKET_KEYS)
    stamps = _stamps(targets.index, MARKET_KEYS)
    if odds.empty or targets.empty:
        return values, stamps

    snap = odds.copy()
    snap["fetched_at"] = as_utc(snap["fetched_at"])  # naive UTC -> aware UTC before comparing
    snap["p"] = [no_vig_home(h, a) for h, a in zip(snap["home_ml_odds"], snap["away_ml_odds"])]
    snap = snap.dropna(subset=["p", "fetched_at"])
    frame = targets[["espn", "as_of"]].reset_index().dropna(subset=["espn"])
    merged = frame.merge(snap, left_on="espn", right_on="game_id", how="inner", suffixes=("", "_odds"))
    merged = merged[merged["fetched_at"] < merged["as_of"]]
    first = merged.sort_values(["fetched_at", "p"], kind="stable").groupby("game_id", sort=False).head(1)
    first = first.set_index("game_id")
    values.loc[first.index, "opening_home_no_vig"] = first["p"].astype("float64")
    stamps.loc[first.index, "opening_home_no_vig"] = first["fetched_at"].astype(TS_DTYPE)
    return values, stamps


# ---------------------------------------------------------------------------
# Availability family (player_status_snapshots, 15.1-14)
# ---------------------------------------------------------------------------

def availability_family(targets: pd.DataFrame, snapshots: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Injury and roster counts from snapshots captured strictly before as_of (home minus away).

    `snapshots` holds player_status_snapshots rows (game_id is the ESPN id). Rules:

    * Only rows with `snapshot_at < as_of` count; a row at exactly as_of or later is ignored.
    * The latest such row per (game, player) wins.
    * Team and position come from the snapshot row itself; the players tables are never read, so a
      later trade or status change cannot move a past value. Rows with NULL team (written before
      15.1-14) or a team that is neither side of the game are ignored.
    * A game with no usable row is NaN for every key: unknown is never healthy.
    * OUT is injury_status 'out' or roster_status 'ir'; DQ is 'doubtful' or 'questionable'; the QB
      flag is 1 when a QB is OUT or doubtful. It cannot tell a starter from a backup.
    """
    values = _floats(targets.index, AVAIL_KEYS)
    stamps = _stamps(targets.index, AVAIL_KEYS)
    if snapshots.empty or targets.empty:
        return values, stamps

    snap = snapshots.copy()
    snap["snapshot_at"] = as_utc(snap["snapshot_at"])
    snap = snap.dropna(subset=["snapshot_at", "team_abbr"])
    frame = targets[["espn", "as_of", "home_team", "away_team"]].reset_index().dropna(subset=["espn"])
    merged = frame.merge(snap, left_on="espn", right_on="game_id", how="inner", suffixes=("", "_snap"))
    merged = merged[merged["snapshot_at"] < merged["as_of"]]
    if merged.empty:
        return values, stamps
    team = merged["team_abbr"].map(canon_team)
    merged = merged.assign(side=np.where(team == merged["home_team"], "home",
                                         np.where(team == merged["away_team"], "away", "")))
    merged = merged[merged["side"] != ""]
    if merged.empty:
        return values, stamps
    merged = merged.sort_values(["snapshot_at", "snapshot_id"] if "snapshot_id" in merged.columns
                                else ["snapshot_at"], kind="stable")
    latest = merged.groupby(["game_id", "player_id"], sort=False).tail(1)  # game_id here = nflverse id

    injury = latest["injury_status"].fillna("").astype(str).str.strip().str.lower()
    roster = latest["roster_status"].fillna("").astype(str).str.strip().str.lower()
    out = (injury == "out") | (roster == "ir")
    dq = injury.isin(["doubtful", "questionable"])
    is_qb = latest["position_abbr"].fillna("").astype(str).str.strip().str.upper() == "QB"
    sign = np.where(latest["side"] == "home", 1.0, -1.0)
    scored = pd.DataFrame({
        "game": latest["game_id"].to_numpy(),
        "out": out.to_numpy() * sign,
        "dq": dq.to_numpy() * sign,
        "qb_home": ((out | (injury == "doubtful")) & is_qb & (latest["side"] == "home")).to_numpy().astype(float),
        "qb_away": ((out | (injury == "doubtful")) & is_qb & (latest["side"] == "away")).to_numpy().astype(float),
        "at": latest["snapshot_at"].to_numpy(),
    })
    grouped = scored.groupby("game", sort=False)
    out_diff = grouped["out"].sum()
    dq_diff = grouped["dq"].sum()
    qb_diff = (grouped["qb_home"].max() - grouped["qb_away"].max())
    seen = pd.Series(latest["snapshot_at"].to_numpy(), index=latest["game_id"].to_numpy()).groupby(level=0).max()
    idx = out_diff.index
    values.loc[idx, "avail_out_diff"] = out_diff.astype("float64")
    values.loc[idx, "avail_dq_diff"] = dq_diff.astype("float64")
    values.loc[idx, "avail_qb_out_diff"] = qb_diff.astype("float64")
    stamp = pd.Series(pd.to_datetime(seen.loc[idx]), index=idx).astype(TS_DTYPE)
    for col in AVAIL_KEYS:
        stamps.loc[idx, col] = stamp
    return values, stamps
