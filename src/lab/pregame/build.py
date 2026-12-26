"""build_pregame_features: the single entry point that turns stored data into as-of feature rows.

Learner note (as_of). Every game has a prediction time, `as_of = kickoff_utc - 60 minutes`. A feature may
only use data that was knowable strictly before as_of. The backtest and the live writer (plan 10) both build
features at this same as_of, so a row written later cannot change them and a backtest cannot cheat.

Returns two frames with the same index (game_id):
  features    one column per requested feature key, plus `as_of`, `kickoff_utc`, `season`, `week`
  provenance  one column per feature key: the latest source timestamp that value depends on
The leakage tests assert `provenance < as_of < kickoff_utc` for every value (tests/lab/test_leakage_asof.py).

Session rule (X-1). Phase 13.1 kills a connection that sits idle inside a transaction for 60 seconds, and
Elo, rolling windows and ratings are CPU work. So this module reads every source table first, then calls
`db.commit()` so no transaction is open, and only then runs the pandas work. With `fit_missing=True` each
missing weekly fit goes through plan 06's `ensure_fit` (load, commit, fit, write) before the loads.

All SQL is `text()` with bound parameters; nothing from the caller is formatted into a statement.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Iterable, Optional

import pandas as pd
from sqlalchemy import bindparam, text

from src.lab.availability import FEATURE_LEAD
from src.lab.pregame import nfl
from src.lab.pregame.catalog import CATALOG, SPORT_NFL, features_for

# as_of = kickoff_utc - 60 minutes; shared by the backtest and the live writer
LEAD_MINUTES = int(FEATURE_LEAD.total_seconds() // 60)

_GAME_COLUMNS = ["game_id", "season", "season_type", "week", "gameday", "kickoff_utc", "home_team",
                 "away_team", "home_score", "away_score", "espn", "roof", "stadium_id", "div_game"]
_GAMES_SQL = text(
    "SELECT game_id, season, season_type, week, gameday, kickoff_utc, home_team, away_team, "
    "home_score, away_score, espn, roof, stadium_id, div_game "
    "FROM nflverse_games WHERE season_type IN ('REG', 'POST')"
)
_TEAM_GAME_COLUMNS = [
    "game_id", "team", "side", "sum_epa", "n_epa", "sum_succ", "n_succ", "sum_pass_oe", "n_pass_oe",
    "expl", "rz_trips", "rz_td", "pace_sec", "pace_n", "npace_sec", "npace_n", "sacks", "sack_d",
    "plays", "turnovers",
]
_TEAM_GAME_SQL = text(f"SELECT {', '.join(_TEAM_GAME_COLUMNS)} FROM nflverse_team_game")
_WEATHER_SQL = text(
    "SELECT game_id, lead_label, available_at, temp_f, wind_mph, precip_prob FROM weather_forecasts"
)
_ODDS_SQL = text(
    "SELECT game_id, home_ml_odds, away_ml_odds, fetched_at FROM game_odds_history "
    "WHERE sport = 'nfl' AND game_id IN :ids"
).bindparams(bindparam("ids", expanding=True))
_SNAPSHOT_COLUMNS = ["game_id", "player_id", "snapshot_at", "injury_status", "roster_status",
                     "team_abbr", "position_abbr", "snapshot_id"]
# snapshot_id breaks a tie between two snapshots of one (game, player) at the same instant, so "the latest
# snapshot before as_of" is the same row on every run
_SNAPSHOT_SQL = text(
    "SELECT game_id, player_id, snapshot_at, injury_status, roster_status, team_abbr, position_abbr, "
    "id AS snapshot_id FROM player_status_snapshots WHERE game_id IN :ids ORDER BY snapshot_at, id"
).bindparams(bindparam("ids", expanding=True))


def _frame(db, statement, columns: list[str], params: Optional[dict] = None) -> pd.DataFrame:
    rows = db.execute(statement, params or {}).fetchall()
    return pd.DataFrame([tuple(r) for r in rows], columns=columns)


def _resolve_keys(sport: str, feature_keys: Optional[Iterable[str]], include_market: bool) -> list[str]:
    if sport != SPORT_NFL:
        raise ValueError(f"unsupported sport {sport!r}; only {SPORT_NFL!r} has a feature registry")
    if feature_keys is None:
        return features_for(sport, "blended" if include_market else "performance")
    keys = list(dict.fromkeys(feature_keys))
    unknown = [k for k in keys if k not in CATALOG]
    if unknown:
        raise ValueError(f"unknown feature keys: {unknown}")
    market = [k for k in keys if CATALOG[k].uses_market]
    if market and not include_market:
        raise ValueError(f"market features {market} need include_market=True (blended variant only)")
    return [k for k in CATALOG if k in keys]  # catalog order


def _select_targets(games: pd.DataFrame, game_ids, seasons) -> pd.DataFrame:
    targets = games
    if game_ids is not None:
        wanted = list(dict.fromkeys(game_ids))
        missing = sorted(set(wanted) - set(games["game_id"]))
        if missing:
            raise ValueError(f"unknown game ids: {missing[:10]}")
        targets = targets[targets["game_id"].isin(wanted)]
    if seasons is not None:
        targets = targets[targets["season"].isin(list(seasons))]
    no_kickoff = targets.loc[targets["kickoff_utc"].isna(), "game_id"].tolist()
    if no_kickoff:  # never invent a kickoff time: without one there is no as_of
        raise ValueError(f"games without kickoff_utc cannot be built: {no_kickoff[:10]}")
    return targets


def _load_fits(db, targets: pd.DataFrame, fit_missing: bool, rating_min_plays: int,
               alpha: Optional[float] = None) -> dict:
    """Stored weekly rating fits for the targets' (season, week) pairs.

    A stored fit is used only when it was built with the expected alpha and the schedule's week cutoff
    (WR-01): a game count alone cannot tell that the tuned alpha or a kickoff time has changed. With
    `fit_missing` a missing or incompatible fit is (re)built first; otherwise an incompatible fit counts as
    missing, so its week gets no ratings features rather than numbers from an old recipe.
    """
    from sqlalchemy import select

    from src.lab.ratings import store
    from src.lab.ratings.ridge_unit import ALPHA_SELECTED
    from src.models import RatingFit

    alpha = ALPHA_SELECTED if alpha is None else float(alpha)
    pairs = sorted({(int(s), int(w)) for s, w in zip(targets["season"], targets["week"]) if not pd.isna(w)})
    cutoffs = {p: store.week_cutoff(db, *p) for p in pairs}

    def stored() -> dict:
        rows = db.execute(select(RatingFit.id, RatingFit.season, RatingFit.week, RatingFit.alpha,
                                 RatingFit.cutoff_utc).where(
            RatingFit.sport == store.SPORT, RatingFit.kind == store.KIND)).all()
        return {(r.season, r.week): r for r in rows}

    def current(rows: dict) -> dict:
        return {p: rows[p].id for p in pairs if p in rows and cutoffs[p] is not None
                and store.same_fit_config(rows[p].alpha, rows[p].cutoff_utc, alpha, cutoffs[p])}

    ids = current(stored())
    missing = [p for p in pairs if p not in ids]
    if fit_missing and missing:
        from src.lab.ratings.ridge_unit import load_game_frame, load_play_frame
        plays = load_play_frame(db)   # each loader ends its own transaction (X-1)
        rating_games = load_game_frame(db)
        for season, week in missing:
            store.ensure_fit(db, season, week, alpha=alpha, plays=plays, games=rating_games,
                             min_plays=rating_min_plays)
        cutoffs = {p: store.week_cutoff(db, *p) for p in pairs}
        ids = current(stored())
    return {p: store.load_fit(db, ids[p]) for p in pairs if p in ids}


def build_pregame_features(
    db, *, game_ids: Optional[Iterable[str]] = None, seasons: Optional[Iterable[int]] = None,
    lead_minutes: int = LEAD_MINUTES, feature_keys: Optional[Iterable[str]] = None,
    include_market: bool = False, fit_missing: bool = False, rating_min_plays: int = 5000,
    sport: str = SPORT_NFL,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Build as-of features for the chosen games (all REG and POST games when no filter is given).

    Raises ValueError for a lead outside [0, LEAD_MINUTES], for unknown keys, for market keys without `include_market=True`, for unknown game
    ids, and for any target game with no `kickoff_utc`. Targets may be unplayed (the live writer's case).
    """
    keys = _resolve_keys(sport, feature_keys, include_market)
    if not 0 <= lead_minutes <= LEAD_MINUTES:
        # weekly fits and training sets are bounded for a lead of at most LEAD_MINUTES (availability.training_bound)
        raise ValueError(f"lead_minutes must be in [0, {LEAD_MINUTES}]: weekly fits are bounded for that lead")
    wanted = set(keys)

    # ---- read phase: every source is loaded once, then the transaction is ended ----------------------
    raw_games = _frame(db, _GAMES_SQL, _GAME_COLUMNS)
    games = nfl.prepare_games(raw_games)
    targets = _select_targets(games, game_ids, seasons)

    fits: dict = {}
    if wanted & (set(nfl.RATING_KEYS) | set(nfl.POINTS_RATING_KEYS)):
        fits = _load_fits(db, targets, fit_missing, rating_min_plays)
    team_game = pd.DataFrame(columns=_TEAM_GAME_COLUMNS)
    if wanted & set(nfl.ROLLING_KEYS):
        team_game = _frame(db, _TEAM_GAME_SQL, _TEAM_GAME_COLUMNS)
    forecasts = pd.DataFrame(columns=["game_id", "lead_label", "available_at", "temp_f", "wind_mph", "precip_prob"])
    if wanted & set(nfl.WEATHER_KEYS):
        forecasts = _frame(db, _WEATHER_SQL, list(forecasts.columns))
    odds = pd.DataFrame(columns=["game_id", "home_ml_odds", "away_ml_odds", "fetched_at"])
    if wanted & set(nfl.MARKET_KEYS):
        espn_ids = [e for e in targets["espn"].dropna().unique().tolist()]
        if espn_ids:
            odds = _frame(db, _ODDS_SQL, list(odds.columns), {"ids": espn_ids})
    snapshots = pd.DataFrame(columns=_SNAPSHOT_COLUMNS)
    if wanted & set(nfl.AVAIL_KEYS):
        snap_ids = [e for e in targets["espn"].dropna().unique().tolist()]
        if snap_ids:
            snapshots = _frame(db, _SNAPSHOT_SQL, _SNAPSHOT_COLUMNS, {"ids": snap_ids})
    db.commit()  # X-1: nothing below touches the database, so no transaction may stay open

    # ---- CPU phase -----------------------------------------------------------------------------------
    targets = targets.assign(as_of=targets["kickoff_utc"] - timedelta(minutes=lead_minutes))
    targets = targets.sort_values(["kickoff_utc", "game_id"], kind="stable").set_index("game_id")

    value_parts: list[pd.DataFrame] = []
    stamp_parts: list[pd.DataFrame] = []

    def add(parts: tuple[pd.DataFrame, pd.DataFrame]) -> None:
        value_parts.append(parts[0])
        stamp_parts.append(parts[1])

    if wanted & set(nfl.ELO_KEYS):
        add(nfl.elo_family(games, targets))
    if wanted & set(nfl.RATING_KEYS):
        add(nfl.ratings_family(games, targets, fits))
    if wanted & set(nfl.POINTS_RATING_KEYS):
        add(nfl.points_total_family(games, targets, fits))
    if wanted & set(nfl.ROLLING_KEYS):
        add(nfl.rolling_family(games, team_game, targets, wanted=wanted))
    if wanted & set(nfl.SCHEDULE_KEYS):
        add(nfl.schedule_family(games, targets))
    if wanted & set(nfl.WEATHER_KEYS):
        add(nfl.weather_family(targets, forecasts))
    if wanted & set(nfl.MARKET_KEYS):
        add(nfl.market_family(targets, odds))
    if wanted & set(nfl.AVAIL_KEYS):
        add(nfl.availability_family(targets, snapshots))

    index = targets.index
    values = pd.concat(value_parts, axis=1) if value_parts else pd.DataFrame(index=index)
    stamps = pd.concat(stamp_parts, axis=1) if stamp_parts else pd.DataFrame(index=index)
    features = values[keys].copy()
    provenance = stamps[keys].copy()
    features["as_of"] = targets["as_of"]
    features["kickoff_utc"] = targets["kickoff_utc"]
    features["season"] = targets["season"].astype("int64")
    features["week"] = targets["week"]
    return features, provenance
