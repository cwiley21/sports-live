"""Export dataset allowlist (plan 15.1-22, D-21, D-22, LAB-151-06).

Learner notes
-------------
* A dataset is a fixed recipe: an id, a fixed list of output columns (name and kind), the filters it accepts and a
  `build(filters)` function that returns a SQLAlchemy Core SELECT. Nothing a caller types ever becomes SQL text, a
  column name or a path: dataset ids are looked up in `DATASETS`, filter names are looked up in the dataset's own
  filter specs, and every filter value is typed, bounded and passed as a bound parameter.
* `validate_filters` returns the NORMALIZED filter dict (the only thing that is stored, echoed in the `_filters`
  provenance column and rebuilt into a query again when a queued job runs, so the job re-validates it).
* Every SELECT has a stable ORDER BY on the table's key so two exports of the same data are comparable.
* No dataset reads the licensed FTN charting table, a raw_json column, a model artifact or fit internal, or a secret.
* Licensed values that were copied into `analytics_values` never leave through an export either: `advanced_metrics`
  drops FTN-derived rows (an FTN catalog metric key, or a `source_ref` of the form `nflverse:ftn:...`) and every
  Sportradar trial row (`source_key` sportradar, purged when the trial ends). `licensed_exclusion` is that filter.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Callable, Optional

from sqlalchemy import Boolean, and_, DateTime, Float, Integer, String, cast, func, literal, null, or_, select

from src.analytics.nfl.catalog import CATALOG as _NFL_CATALOG
from src.lab.defaults import get_model
from src.models import (AnalyticsValue, BacktestPrediction, Game, GameOddsHistory, LabPropWindow, LabRun,
                        LabRunPrediction, LivePrediction, LivePredictionGrade, ModelVersion, NflverseGame,
                        PlayerGameStat, PlayerPropHistory, PregameFeatureValue, TeamGameStat)

PROVENANCE_COLUMNS = ("_dataset", "_source_table", "_export_id", "_exported_at", "_filters")
KINDS = ("text", "int", "float", "bool", "datetime")
SPORTS = ("nfl", "nba", "mlb")
SEASON_MIN, SEASON_MAX = 1946, 2100
_SEASON_TYPE_CODES = {"REG": 2, "POST": 3}  # ESPN season_type codes used by the games and stats tables
_ID_PATTERN = r"[A-Za-z0-9_.:\-]{1,50}"
_TEAM_PATTERN = r"[A-Za-z0-9]{2,5}"
_KEY_PATTERN = r"[a-z0-9_.:\-]{1,80}"


class ExportError(Exception):
    """A request the export service refuses. `code` and `field` are fixed text, never caller text."""

    def __init__(self, code: str, field: str = ""):
        super().__init__(code)
        self.code = code
        self.field = field


@dataclass(frozen=True)
class Col:
    name: str
    kind: str
    expr: Any = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class FilterSpec:
    name: str
    kind: str  # int | choice | str | date
    choices: tuple = ()
    lo: Optional[int] = None
    hi: Optional[int] = None
    pattern: Optional[str] = None
    required: bool = False


def _season_filters():
    return (FilterSpec("season_from", "int", lo=SEASON_MIN, hi=SEASON_MAX),
            FilterSpec("season_to", "int", lo=SEASON_MIN, hi=SEASON_MAX))


@dataclass(frozen=True)
class Dataset:
    id: str
    label: str
    columns: tuple
    filters: tuple
    build: Callable[[dict], Any] = field(compare=False, repr=False)
    source_table: Callable[[dict], str] = field(compare=False, repr=False)
    order_note: str = ""
    restricted: bool = False
    extra_validate: Optional[Callable[[dict], None]] = field(default=None, compare=False, repr=False)
    run_id_of: Callable[[dict], Optional[int]] = field(default=lambda f: None, compare=False, repr=False)

    @property
    def column_names(self) -> tuple:
        return tuple(c.name for c in self.columns)


def _check_value(spec: FilterSpec, value: Any) -> Any:
    if spec.kind == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            raise ExportError("invalid_filter_type", spec.name)
        if (spec.lo is not None and value < spec.lo) or (spec.hi is not None and value > spec.hi):
            raise ExportError("filter_out_of_range", spec.name)
        return int(value)
    if not isinstance(value, str):
        raise ExportError("invalid_filter_type", spec.name)
    if spec.kind == "choice":
        if value not in spec.choices:
            raise ExportError("filter_not_allowed", spec.name)
        return value
    if spec.kind == "str":
        if len(value) > 80 or re.fullmatch(spec.pattern or r"", value) is None:
            raise ExportError("invalid_filter_value", spec.name)
        return value
    if spec.kind == "date":
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) is None:
            raise ExportError("invalid_filter_value", spec.name)
        try:
            parsed = date.fromisoformat(value)
        except ValueError:
            raise ExportError("invalid_filter_value", spec.name) from None
        if not (2000 <= parsed.year <= 2100):
            raise ExportError("filter_out_of_range", spec.name)
        return parsed.isoformat()
    raise ExportError("invalid_filter_type", spec.name)  # unreachable for the declared kinds


def validate_filters(dataset: Dataset, raw: Any) -> dict:
    """The normalized filters; ExportError for an unknown name, a wrong type or an out-of-range value."""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ExportError("invalid_filters", "filters")
    specs = {s.name: s for s in dataset.filters}
    for name in raw:
        if name not in specs:
            raise ExportError("unknown_filter", str(name)[:40])
    out: dict = {}
    for name, spec in specs.items():
        if name in raw and raw[name] is not None:
            out[name] = _check_value(spec, raw[name])
        elif spec.required:
            raise ExportError("filter_required", name)
    lo, hi = out.get("season_from"), out.get("season_to")
    if lo is not None and hi is not None and lo > hi:
        raise ExportError("filter_out_of_range", "season_to")
    if out.get("fetched_from") and out.get("fetched_to") and out["fetched_from"] > out["fetched_to"]:
        raise ExportError("filter_out_of_range", "fetched_to")
    if dataset.extra_validate is not None:
        dataset.extra_validate(out)
    return out


# ---- builders ----------------------------------------------------------------------------------------------

def _select(columns: tuple):
    return select(*[c.expr.label(c.name) for c in columns])


def _ntext():
    return cast(null(), String)


def _nfloat():
    return cast(null(), Float)


def _season_range(q, col, f):
    if "season_from" in f:
        q = q.where(col >= f["season_from"])
    if "season_to" in f:
        q = q.where(col <= f["season_to"])
    return q


def _fetched_range(q, col, f):
    if "fetched_from" in f:
        q = q.where(col >= datetime.fromisoformat(f["fetched_from"]))
    if "fetched_to" in f:  # inclusive end date: strictly before the next midnight
        q = q.where(col < datetime.fromisoformat(f["fetched_to"]) + timedelta(days=1))
    return q


# games -------------------------------------------------------------------------------------------------------
_GAMES_NFL = (
    Col("game_id", "text", NflverseGame.game_id), Col("sport", "text", literal("nfl")),
    Col("season", "int", NflverseGame.season), Col("season_type", "text", NflverseGame.season_type),
    Col("week", "int", NflverseGame.week), Col("game_date", "datetime", NflverseGame.gameday),
    Col("kickoff_utc", "datetime", NflverseGame.kickoff_utc), Col("home_team", "text", NflverseGame.home_team),
    Col("away_team", "text", NflverseGame.away_team), Col("home_score", "int", NflverseGame.home_score),
    Col("away_score", "int", NflverseGame.away_score), Col("spread_line", "float", NflverseGame.spread_line),
    Col("total_line", "float", NflverseGame.total_line), Col("home_moneyline", "int", NflverseGame.home_moneyline),
    Col("away_moneyline", "int", NflverseGame.away_moneyline), Col("roof", "text", NflverseGame.roof),
    Col("surface", "text", NflverseGame.surface), Col("state", "text", _ntext()),
    Col("completed", "bool", cast(null(), Boolean)),
    Col("venue", "text", _ntext()),
)
GAMES_COLUMNS = tuple(Col(c.name, c.kind) for c in _GAMES_NFL)


def _games_other(sport: str) -> tuple:
    g = Game
    return (
        Col("game_id", "text", g.espn_id), Col("sport", "text", g.sport),
        Col("season", "int", g.season), Col("season_type", "text", cast(g.season_type, String)),
        Col("week", "int", g.week), Col("game_date", "datetime", g.game_date),
        Col("kickoff_utc", "datetime", cast(null(), DateTime(timezone=True))),
        Col("home_team", "text", g.home_team_abbr), Col("away_team", "text", g.away_team_abbr),
        Col("home_score", "int", g.home_score), Col("away_score", "int", g.away_score),
        Col("spread_line", "float", _nfloat()), Col("total_line", "float", _nfloat()),
        Col("home_moneyline", "int", cast(null(), Integer)),
        Col("away_moneyline", "int", cast(null(), Integer)),
        Col("roof", "text", _ntext()), Col("surface", "text", _ntext()), Col("state", "text", g.state),
        Col("completed", "bool", g.completed), Col("venue", "text", g.venue),
    )


def _build_games(f: dict):
    sport = f.get("sport", "nfl")
    if sport == "nfl":
        t = NflverseGame
        q = _select(_GAMES_NFL)
        q = _season_range(q, t.season, f)
        if "season_type" in f:
            q = q.where(t.season_type == f["season_type"])
        if "team" in f:
            q = q.where((t.home_team == f["team"].upper()) | (t.away_team == f["team"].upper()))
        if "game_id" in f:
            q = q.where(t.game_id == f["game_id"])
        return q.order_by(t.game_id)
    g = Game
    q = _select(_games_other(sport)).where(g.sport == sport)
    q = _season_range(q, g.season, f)
    if "season_type" in f:
        q = q.where(g.season_type == _SEASON_TYPE_CODES[f["season_type"]])
    if "team" in f:
        q = q.where((g.home_team_abbr == f["team"].upper()) | (g.away_team_abbr == f["team"].upper()))
    if "game_id" in f:
        q = q.where(g.espn_id == f["game_id"])
    return q.order_by(g.id)


def _games_source(f: dict) -> str:
    return "nflverse_games" if f.get("sport", "nfl") == "nfl" else "games"


# player_stats ------------------------------------------------------------------------------------------------
_PS_FIELDS = (
    ("min", "float"), ("pts", "int"), ("reb", "int"), ("oreb", "int"), ("dreb", "int"), ("ast", "int"),
    ("stl", "int"), ("blk", "int"), ("tov", "int"), ("pf", "int"), ("fgm", "int"), ("fga", "int"),
    ("fg3m", "int"), ("fg3a", "int"), ("ftm", "int"), ("fta", "int"), ("plus_minus", "int"),
    ("pass_cmp", "int"), ("pass_att", "int"), ("pass_yds", "int"), ("pass_td", "int"), ("pass_int", "int"),
    ("pass_sacks", "int"), ("pass_rating", "float"), ("rush_att", "int"), ("rush_yds", "int"),
    ("rush_td", "int"), ("rec", "int"), ("rec_tgts", "int"), ("rec_yds", "int"), ("rec_td", "int"),
    ("def_tot", "int"), ("def_solo", "int"), ("def_sacks", "float"), ("def_int", "int"), ("fum_lost", "int"),
    ("kick_fgm", "int"), ("kick_fga", "int"), ("bat_ab", "int"), ("bat_r", "int"), ("bat_h", "int"),
    ("bat_hr", "int"), ("bat_rbi", "int"), ("bat_bb", "int"), ("bat_so", "int"), ("pit_outs", "int"),
    ("pit_h", "int"), ("pit_er", "int"), ("pit_bb", "int"), ("pit_k", "int"),
)
_PS = PlayerGameStat
PLAYER_STATS_COLUMNS = (
    Col("player_id", "int", _PS.player_id), Col("game_id", "int", _PS.game_id), Col("sport", "text", _PS.sport),
    Col("season", "int", _PS.season), Col("season_type", "int", _PS.season_type),
    Col("game_date", "datetime", _PS.game_date), Col("team_abbr", "text", _PS.team_abbr),
    Col("opponent_abbr", "text", _PS.opponent_abbr), Col("home_away", "text", _PS.home_away),
    Col("starter", "bool", _PS.starter), Col("did_not_play", "bool", _PS.did_not_play),
    *[Col(n, k, getattr(_PS, n)) for n, k in _PS_FIELDS],
)


def _stats_common(q, t, f):
    if "sport" in f:
        q = q.where(t.sport == f["sport"])
    q = _season_range(q, t.season, f)
    if "season_type" in f:
        q = q.where(t.season_type == _SEASON_TYPE_CODES[f["season_type"]])
    if "team" in f:
        q = q.where(t.team_abbr == f["team"].upper())
    if "game_id" in f:
        q = q.where(t.game_id == f["game_id"])
    return q


def _build_player_stats(f: dict):
    q = _stats_common(_select(PLAYER_STATS_COLUMNS), _PS, f)
    if "player_id" in f:
        q = q.where(_PS.player_id == f["player_id"])
    return q.order_by(_PS.id)


# team_stats --------------------------------------------------------------------------------------------------
_TS = TeamGameStat
_TS_FIELDS = (
    ("points_for", "int"), ("points_against", "int"), ("total_yds", "int"), ("pass_yds", "int"),
    ("rush_yds", "int"), ("turnovers", "int"), ("top_seconds", "int"), ("fgm", "int"), ("fga", "int"),
    ("fg3m", "int"), ("fg3a", "int"), ("ftm", "int"), ("fta", "int"), ("reb", "int"), ("ast", "int"),
    ("tov", "int"), ("hits", "int"), ("home_runs", "int"), ("walks", "int"), ("strikeouts", "int"),
    ("errors", "int"), ("lob", "int"),
)
TEAM_STATS_COLUMNS = (
    Col("team_abbr", "text", _TS.team_abbr), Col("game_id", "int", _TS.game_id), Col("sport", "text", _TS.sport),
    Col("season", "int", _TS.season), Col("season_type", "int", _TS.season_type),
    Col("game_date", "datetime", _TS.game_date), Col("opponent_abbr", "text", _TS.opponent_abbr),
    Col("home_away", "text", _TS.home_away),
    *[Col(n, k, getattr(_TS, n)) for n, k in _TS_FIELDS],
)


def _build_team_stats(f: dict):
    return _stats_common(_select(TEAM_STATS_COLUMNS), _TS, f).order_by(_TS.id)


_SEASON_TYPE = FilterSpec("season_type", "choice", choices=("REG", "POST"))
_SPORT = FilterSpec("sport", "choice", choices=SPORTS)
_TEAM = FilterSpec("team", "str", pattern=_TEAM_PATTERN)

DATASETS: dict = {}


def _register(ds: Dataset) -> Dataset:
    DATASETS[ds.id] = ds
    return ds


_register(Dataset(
    id="games", label="Games", columns=GAMES_COLUMNS,
    filters=(_SPORT, *_season_filters(), _SEASON_TYPE, _TEAM, FilterSpec("game_id", "str", pattern=_ID_PATTERN)),
    build=_build_games, source_table=_games_source, order_note="game_id (nfl) or games.id"))
_register(Dataset(
    id="player_stats", label="Player game stats", columns=PLAYER_STATS_COLUMNS,
    filters=(_SPORT, *_season_filters(), _SEASON_TYPE, _TEAM, FilterSpec("game_id", "int", lo=1, hi=2_147_483_647),
             FilterSpec("player_id", "int", lo=1, hi=2_147_483_647)),
    build=_build_player_stats, source_table=lambda f: "player_game_stats", order_note="player_game_stats.id"))
_register(Dataset(
    id="team_stats", label="Team game stats", columns=TEAM_STATS_COLUMNS,
    filters=(_SPORT, *_season_filters(), _SEASON_TYPE, _TEAM, FilterSpec("game_id", "int", lo=1, hi=2_147_483_647)),
    build=_build_team_stats, source_table=lambda f: "team_game_stats", order_note="team_game_stats.id"))


_FETCHED = (FilterSpec("fetched_from", "date"), FilterSpec("fetched_to", "date"))

# advanced_metrics (restricted analytics values; value_json and source_ref are never exported) -----------------
_AV = AnalyticsValue
ADVANCED_METRICS_COLUMNS = (
    Col("metric_key", "text", _AV.metric_key), Col("calc_version", "int", _AV.calc_version),
    Col("source_key", "text", _AV.source_key), Col("sport", "text", _AV.sport),
    Col("entity_type", "text", _AV.entity_type), Col("entity_key", "text", _AV.entity_key),
    Col("scope", "text", _AV.scope), Col("period_key", "text", _AV.period_key),
    Col("version", "int", _AV.version), Col("value_num", "float", _AV.value_num),
    Col("value_text", "text", _AV.value_text), Col("sample_size", "int", _AV.sample_size),
    Col("source_as_of", "datetime", _AV.source_as_of), Col("fetched_at", "datetime", _AV.fetched_at),
    Col("available_at", "datetime", _AV.available_at),
)


# Licensed sources that must never be exported (FTN charting terms; Sportradar trial terms).
FTN_METRIC_KEYS = tuple(sorted(k for k, e in _NFL_CATALOG.items() if e.source_kind == "ftn"))
EXCLUDED_SOURCE_KEYS = ("sportradar",)
_FTN_SOURCE_REF = "%:ftn:%"


def licensed_exclusion():
    """The WHERE clause that removes FTN-derived and Sportradar trial rows from analytics_values."""
    return and_(
        _AV.source_key.notin_(EXCLUDED_SOURCE_KEYS),
        _AV.source_key.notlike("sportradar%"),
        _AV.metric_key.notin_(FTN_METRIC_KEYS),
        or_(_AV.source_ref.is_(None), _AV.source_ref.notlike(_FTN_SOURCE_REF)),
    )


def _build_advanced_metrics(f: dict):
    q = _select(ADVANCED_METRICS_COLUMNS).where(licensed_exclusion())
    for name in ("sport", "metric_key", "entity_type", "scope", "entity_key", "source_key"):
        if name in f:
            q = q.where(getattr(_AV, name) == f[name])
    return _fetched_range(q, _AV.fetched_at, f).order_by(_AV.id)


# game_odds_history -------------------------------------------------------------------------------------------
_GO = GameOddsHistory
GAME_ODDS_COLUMNS = (
    Col("game_id", "text", _GO.game_id), Col("sport", "text", _GO.sport),
    Col("home_ml_odds", "int", _GO.home_ml_odds), Col("away_ml_odds", "int", _GO.away_ml_odds),
    Col("spread", "float", _GO.spread), Col("spread_odds", "int", _GO.spread_odds),
    Col("spread_away_odds", "int", _GO.spread_away_odds), Col("total", "float", _GO.total),
    Col("over_odds", "int", _GO.over_odds), Col("under_odds", "int", _GO.under_odds),
    Col("source", "text", _GO.source), Col("fetched_at", "datetime", _GO.fetched_at),
)


def _build_game_odds(f: dict):
    q = _select(GAME_ODDS_COLUMNS)
    if "sport" in f:
        q = q.where(_GO.sport == f["sport"])
    if "game_id" in f:
        q = q.where(_GO.game_id == f["game_id"])
    return _fetched_range(q, _GO.fetched_at, f).order_by(_GO.id)


# prop_history (adds the snapshot window label when the fetch time equals a ledger capture time) ------------------
_PP = PlayerPropHistory
_WINDOW_LABEL = (select(func.min(LabPropWindow.label))
                 .where(LabPropWindow.game_id == _PP.game_id, LabPropWindow.sport == _PP.sport,
                        LabPropWindow.captured_at == _PP.fetched_at)
                 .correlate(_PP).scalar_subquery())
PROP_HISTORY_COLUMNS = (
    Col("game_id", "text", _PP.game_id), Col("sport", "text", _PP.sport), Col("player_id", "text", _PP.player_id),
    Col("player_name", "text", _PP.player_name), Col("team", "text", _PP.team),
    Col("stat_type", "text", _PP.stat_type), Col("line", "float", _PP.line), Col("price", "int", _PP.price),
    Col("source", "text", _PP.source), Col("fetched_at", "datetime", _PP.fetched_at),
    Col("window_label", "text", _WINDOW_LABEL),
)


def _build_prop_history(f: dict):
    q = _select(PROP_HISTORY_COLUMNS)
    for name in ("sport", "game_id", "player_id", "stat_type"):
        if name in f:
            q = q.where(getattr(_PP, name) == f[name])
    return _fetched_range(q, _PP.fetched_at, f).order_by(_PP.id)


# feature_snapshots -------------------------------------------------------------------------------------------
_PF = PregameFeatureValue
FEATURE_COLUMNS = (
    Col("game_id", "text", _PF.game_id), Col("side", "text", _PF.side), Col("feature_key", "text", _PF.feature_key),
    Col("value", "float", _PF.value), Col("as_of", "datetime", _PF.as_of), Col("built_at", "datetime", _PF.built_at),
)


def _build_features(f: dict):
    q = _select(FEATURE_COLUMNS)
    for name in ("game_id", "side", "feature_key"):
        if name in f:
            q = q.where(getattr(_PF, name) == f[name])
    return q.order_by(_PF.id)


# model_predictions -------------------------------------------------------------------------------------------
# One column set for the three sources. A column that does not apply to a source is empty. For a spec run
# (lab_run_predictions) `outcome` is y, `pred_margin` is y_hat and `p_home` is p.
PREDICTION_SOURCES = ("default_backtest", "run", "live")
_I, _F, _T = Integer, Float, String


def _nul(kind):
    return cast(null(), kind)


MODEL_PREDICTIONS_COLUMNS = tuple(Col(n, k) for n, k in (
    ("prediction_source", "text"), ("game_id", "text"), ("entity_id", "text"), ("season", "int"), ("week", "int"),
    ("kickoff_utc", "datetime"), ("p_home", "float"), ("pred_margin", "float"), ("outcome", "float"),
    ("outcome_margin", "float"), ("p_market", "float"), ("p_elo", "float"), ("p_const", "float"),
    ("market_source", "text"), ("created_at", "datetime"), ("home_won", "int"), ("brier", "float"),
    ("brier_market", "float"), ("logloss", "float"), ("graded_at", "datetime"),
    ("_run_id", "int"), ("_spec_hash", "text"), ("_model_key", "text"), ("_model_version_id", "int")))


def _prediction_select(values: dict):
    """A SELECT in MODEL_PREDICTIONS_COLUMNS order; names missing from `values` are typed NULLs."""
    nulls = {"text": _T, "int": _I, "float": _F, "datetime": DateTime(timezone=True)}
    return select(*[(values[c.name] if c.name in values else _nul(nulls[c.kind])).label(c.name)
                    for c in MODEL_PREDICTIONS_COLUMNS])


def _build_model_predictions(f: dict):
    source = f["source"]
    if source == "default_backtest":
        b = BacktestPrediction
        q = _prediction_select({
            "prediction_source": literal("default_backtest"), "game_id": b.game_id, "entity_id": literal(""),
            "season": b.season, "week": b.week, "kickoff_utc": b.kickoff_utc, "p_home": b.p_home,
            "pred_margin": b.pred_margin, "outcome": cast(b.y_home_win, Float), "outcome_margin": b.y_home_margin,
            "p_market": b.p_market, "p_elo": b.p_elo, "p_const": b.p_const, "_run_id": b.run_id,
            "_spec_hash": LabRun.spec_hash, "_model_key": LabRun.model_key}).select_from(
            b.__table__.join(LabRun, LabRun.id == b.run_id)).where(
            LabRun.model_key == f["model_key"], LabRun.status == "done",
            or_(LabRun.created_by.is_(None), LabRun.created_by.notlike("user:%")))
        return _season_range(q, b.season, f).order_by(b.run_id, b.id)
    if source == "run":
        r = LabRunPrediction
        q = _prediction_select({
            "prediction_source": literal("run"), "game_id": r.game_id, "entity_id": r.entity_id, "season": r.season,
            "week": r.block, "kickoff_utc": r.kickoff_utc, "p_home": r.p, "pred_margin": r.y_hat, "outcome": r.y,
            "p_market": r.p_market, "p_elo": r.p_elo, "p_const": r.p_const, "_run_id": r.run_id,
            "_spec_hash": LabRun.spec_hash, "_model_key": LabRun.model_key}).select_from(
            r.__table__.join(LabRun, LabRun.id == r.run_id)).where(
            r.run_id == f["run_id"], LabRun.status == "done")   # never a failed run's partial predictions
        return _season_range(q, r.season, f).order_by(r.id)
    lp, g, mv = LivePrediction, LivePredictionGrade, ModelVersion
    return _prediction_select({
        "prediction_source": literal("live"), "game_id": lp.game_id, "entity_id": literal(""),
        "kickoff_utc": cast(null(), DateTime(timezone=True)), "p_home": lp.p_home, "pred_margin": lp.pred_margin,
        "p_market": lp.market_prob, "market_source": lp.market_source, "created_at": lp.created_at,
        "home_won": g.home_won, "brier": g.brier, "brier_market": g.brier_market, "logloss": g.logloss,
        "graded_at": g.graded_at, "_run_id": mv.backtest_run_id, "_spec_hash": mv.spec_hash,
        "_model_key": mv.model_key, "_model_version_id": lp.model_version_id}).select_from(
        lp.__table__.join(mv, mv.id == lp.model_version_id).outerjoin(g, g.prediction_id == lp.id)).where(
        lp.model_version_id == f["model_version_id"]).order_by(lp.id)


def _validate_predictions(f: dict) -> None:
    needs = {"default_backtest": "model_key", "run": "run_id", "live": "model_version_id"}[f["source"]]
    for name in ("model_key", "run_id", "model_version_id"):
        if name != needs and name in f:
            raise ExportError("filter_not_allowed", name)
    if needs not in f:
        raise ExportError("filter_required", needs)
    if f["source"] == "live":
        for name in ("season_from", "season_to"):
            if name in f:
                raise ExportError("filter_not_allowed", name)
    if f["source"] == "default_backtest":
        try:
            get_model(f["model_key"])
        except ValueError:
            raise ExportError("filter_not_allowed", "model_key") from None


_MAX_ID = 2_147_483_647
_register(Dataset(
    id="advanced_metrics", label="Advanced metrics", columns=ADVANCED_METRICS_COLUMNS, restricted=True,
    filters=(_SPORT, FilterSpec("metric_key", "str", pattern=_KEY_PATTERN),
             FilterSpec("entity_type", "choice", choices=("player", "team", "game", "lineup", "shot")),
             FilterSpec("scope", "choice", choices=("play", "game", "season")),
             FilterSpec("entity_key", "str", pattern=_ID_PATTERN), FilterSpec("source_key", "str", pattern=_KEY_PATTERN),
             *_FETCHED),
    build=_build_advanced_metrics, source_table=lambda f: "analytics_values", order_note="analytics_values.id"))
_register(Dataset(
    id="game_odds_history", label="Game odds history", columns=GAME_ODDS_COLUMNS,
    filters=(_SPORT, FilterSpec("game_id", "str", pattern=_ID_PATTERN), *_FETCHED),
    build=_build_game_odds, source_table=lambda f: "game_odds_history", order_note="game_odds_history.id"))
_register(Dataset(
    id="prop_history", label="Player prop history", columns=PROP_HISTORY_COLUMNS,
    filters=(_SPORT, FilterSpec("game_id", "str", pattern=_ID_PATTERN),
             FilterSpec("player_id", "str", pattern=_ID_PATTERN), FilterSpec("stat_type", "str", pattern=_KEY_PATTERN),
             *_FETCHED),
    build=_build_prop_history, source_table=lambda f: "player_prop_history", order_note="player_prop_history.id"))
_register(Dataset(
    id="feature_snapshots", label="Feature snapshots", columns=FEATURE_COLUMNS,
    filters=(FilterSpec("game_id", "str", pattern=_ID_PATTERN),
             FilterSpec("side", "choice", choices=("home", "away", "game")),
             FilterSpec("feature_key", "str", pattern=_KEY_PATTERN)),
    build=_build_features, source_table=lambda f: "pregame_feature_values", order_note="pregame_feature_values.id"))
_register(Dataset(
    id="model_predictions", label="Model predictions", columns=MODEL_PREDICTIONS_COLUMNS,
    filters=(FilterSpec("source", "choice", choices=PREDICTION_SOURCES, required=True),
             FilterSpec("model_key", "str", pattern=_KEY_PATTERN), FilterSpec("run_id", "int", lo=1, hi=_MAX_ID),
             FilterSpec("model_version_id", "int", lo=1, hi=_MAX_ID), *_season_filters()),
    build=_build_model_predictions,
    source_table=lambda f: {"default_backtest": "backtest_predictions", "run": "lab_run_predictions",
                            "live": "live_predictions"}[f["source"]],
    order_note="run id then row id, or live_predictions.id", extra_validate=_validate_predictions,
    run_id_of=lambda f: f.get("run_id") if f.get("source") == "run" else None))
