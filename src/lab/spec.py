"""ExperimentSpec: the one validated description of an analyst experiment (R-11, D-10, D-11, LAB-151-02).

Learner notes.
  * A spec is DATA, not code. It names a sport, a target, catalog feature keys, seasons and a model type from
    finite enums, plus bounded numeric parameters. There is no field for a path, command or expression, and
    extra fields are forbidden, so nothing outside the curated catalog can be run (T-15.1-51).
  * Canonical form matters for hashes. Features are sorted, defaults are filled in and the JSON has sorted keys
    and no spaces, so two requests that mean the same experiment get the same sha256 and the same run key.
    Visibility is a property of a run, not of the spec, so it is not hashed.
  * Errors never echo caller text. SpecError carries a fixed code and a fixed field name only (T-15.1-49).
  * The same validate_spec runs at the API entry and when a worker reloads a stored spec, so a spec that no
    longer matches the catalog is refused rather than run (T-15.1-50).

Public interface (plans 15.1-16, 18, 19, 21 and 23 rely on these):
  ExperimentSpec, SpecError, validate_spec(raw) -> ExperimentSpec
  ExperimentSpec.canonical_json(), .spec_hash, .model_key ("lab_" + hash[:16]), .to_model_def()
  TARGETS, MODEL_TYPES, PLAYER_STATS, SPEC_VERSION, SPORTS, VARIANTS
  catalog_for(sport, target, variant), feature_family(key), allowed_model_types(target)
  register_entity_catalog(entity, provider), ensure_entity_catalog(entity), snapshot_entity_catalogs(),
  restore_entity_catalogs(snapshot)
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional

from pydantic import BaseModel, ConfigDict, model_validator

from src.lab.defaults import ModelDef
from src.lab.pregame.catalog import CATALOG

SPEC_VERSION = 1
SPORTS = ("nfl", "nba")
VARIANTS = ("performance", "blended")
MAX_FEATURES = 24
MAX_SPAN = 12
MAX_SEASON = 2100
MIN_FIRST_TEST = {"nfl": 2018, "nba": 2019}
FIRST_TRAIN = {"nfl": 2016, "nba": 2017}
PLAYER_STATS = {"nba": ("pts", "reb", "ast", "fg3m"), "nfl": ("pass_yds", "rush_yds", "rec_yds", "rec")}


@dataclass(frozen=True)
class TargetInfo:
    kind: str       # 'binary' | 'continuous'
    entity: str     # 'game' | 'player'
    sports: tuple


TARGETS = {
    "home_win": TargetInfo("binary", "game", SPORTS),
    "home_margin": TargetInfo("continuous", "game", SPORTS),
    "total_points": TargetInfo("continuous", "game", SPORTS),
    "player_stat": TargetInfo("continuous", "player", SPORTS),
}

MODEL_TYPES = {
    "binary": ("logistic", "lightgbm"),
    "continuous": ("linear", "ridge", "lasso", "elastic_net", "lightgbm"),
}

# name -> (type, low, high, default)
_LGBM = {"n_estimators": (int, 10, 400, 100), "learning_rate": (float, 0.01, 0.3, 0.05),
         "num_leaves": (int, 2, 63, 15), "max_depth": (int, 1, 8, 4),
         "min_child_samples": (int, 5, 200, 20)}
PARAM_BOUNDS = {
    "logistic": {"C": (float, 0.001, 100.0, 1.0), "l1_ratio": (float, 0.0, 1.0, 0.0)},
    "linear": {},
    "ridge": {"alpha": (float, 0.001, 1000.0, 1.0)},
    "lasso": {"alpha": (float, 0.0001, 100.0, 0.01)},
    "elastic_net": {"alpha": (float, 0.0001, 100.0, 0.1), "l1_ratio": (float, 0.01, 0.99, 0.5)},
    "lightgbm": _LGBM,
}

_FIELDS = ("spec_version", "sport", "target", "stat", "variant", "features", "first_test_season",
           "last_season", "model_type", "params")

_MESSAGES = {
    "unknown_field": "the spec has a field that is not allowed",
    "unsupported_version": "the spec version is not supported",
    "unknown_sport": "the sport is not supported",
    "unknown_target": "the target is not supported",
    "target_unavailable": "the target is not available yet",
    "stat_required": "this target needs a stat",
    "stat_invalid": "the stat is not valid for this target and sport",
    "unknown_variant": "the variant is not supported",
    "unknown_feature": "a feature is not in the catalog",
    "feature_sport_mismatch": "a feature belongs to another sport",
    "market_in_performance": "a performance spec may not use market features",
    "blended_needs_market": "a blended spec needs a market feature",
    "duplicate_feature": "a feature is listed more than once",
    "too_few_features": "at least one feature is required",
    "too_many_features": "too many features",
    "model_type_mismatch": "the model type does not fit the target",
    "unknown_param": "a parameter is not allowed for this model type",
    "param_out_of_range": "a parameter is outside its allowed range",
    "param_type": "a value has the wrong type or is not finite",
    "seasons_out_of_range": "the seasons are outside the allowed range",
    "season_span_too_long": "the season span is too long",
}


class SpecError(ValueError):
    """A rejected spec. Only a fixed code and a fixed field name; never any caller text."""

    def __init__(self, code: str, field: str = "spec"):
        self.code = code
        self.field = field
        self.message = _MESSAGES.get(code, "invalid spec")
        super().__init__(f"{code}: {field}: {self.message}")


# ---- entity catalogs (the game entity is the pregame CATALOG; plan 15.1-19 registers the player one) ----

ENTITY_CATALOGS: dict[str, Callable[[], Mapping[str, Any]]] = {"game": lambda: CATALOG}


def register_entity_catalog(entity: str, provider: Callable[[], Mapping[str, Any]]) -> None:
    ENTITY_CATALOGS[entity] = provider


def ensure_entity_catalog(entity: str) -> None:
    """Import the module that registers a lazily provided entity catalog (the player one), in every process."""
    if entity == "player" and "player" not in ENTITY_CATALOGS:
        import src.lab.players  # noqa: F401  (registers the player catalog and adapters at import)


def feature_fits_sport(d: Any, sport: str) -> bool:
    """A feature def belongs to a sport, or to every sport when its sport is 'any' (player features)."""
    return d.sport == sport or d.sport == "any"


def snapshot_entity_catalogs() -> dict:
    return dict(ENTITY_CATALOGS)


def restore_entity_catalogs(snapshot: Mapping) -> None:
    ENTITY_CATALOGS.clear()
    ENTITY_CATALOGS.update(snapshot)


def allowed_model_types(target: str) -> tuple:
    return MODEL_TYPES[TARGETS[target].kind]


_FAMILY_PREFIXES = (
    ("Ratings", ("elo", "matchup", "nba_elo", "points_total")),
    ("Form", ("roll_", "nba_net_rtg", "pl_stat", "pl_vol", "pl_opp", "pl_min", "pl_rate", "pl_usg")),
    ("Schedule", ("rest", "div", "travel", "tz_shift", "streak", "nba_rest", "nba_b2b",
                  "home_streak", "away_streak", "pl_home", "pl_rest", "pl_b2b")),
    ("Weather", ("wx_",)),
    ("Market", ("opening", "pl_prop")),
    ("Availability", ("avail_",)),
)


def feature_family(key: str) -> str:
    for family, prefixes in _FAMILY_PREFIXES:
        if key.startswith(prefixes):
            return family
    return "Other"


def _valid_defs(entity: str, sport: str, variant: str) -> dict:
    provider = ENTITY_CATALOGS.get(entity)
    if provider is None:
        return {}
    return {k: d for k, d in provider().items()
            if feature_fits_sport(d, sport) and (variant == "blended" or not d.uses_market)}


def catalog_for(sport: str, target: str, variant: str) -> list[dict]:
    """Feature dicts for exactly the keys validate_spec would accept for this sport, target and variant."""
    if sport not in SPORTS or target not in TARGETS or variant not in VARIANTS:
        return []
    out = []
    ensure_entity_catalog(TARGETS[target].entity)
    for key, d in _valid_defs(TARGETS[target].entity, sport, variant).items():
        out.append({"key": key, "label": d.label, "family": feature_family(key), "sources": list(d.sources),
                    "available_rule": d.available_rule, "uses_market": d.uses_market,
                    "min_season": d.min_season})
    return out


# ---- the model ----

def _fill_params(model_type: str, params: Mapping) -> dict:
    bounds = PARAM_BOUNDS[model_type]
    out = {}
    for name, (typ, _lo, _hi, default) in bounds.items():
        value = params.get(name, default)
        out[name] = float(value) if typ is float else int(value)
    return out


class ExperimentSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    spec_version: int = SPEC_VERSION
    sport: str
    target: str
    stat: Optional[str] = None
    variant: str
    features: tuple
    first_test_season: int
    last_season: Optional[int] = None
    model_type: str
    params: dict = {}

    @model_validator(mode="before")
    @classmethod
    def _canonicalise(cls, data: Any):
        if isinstance(data, dict) and isinstance(data.get("features"), (list, tuple)):
            data = dict(data)
            data["features"] = tuple(sorted(set(data["features"])))
            if data.get("model_type") in PARAM_BOUNDS and isinstance(data.get("params", {}), Mapping):
                try:
                    data["params"] = _fill_params(data["model_type"], data.get("params", {}))
                except (TypeError, ValueError):
                    pass
        return data

    def canonical_dict(self) -> dict:
        return {"spec_version": self.spec_version, "sport": self.sport, "target": self.target,
                "stat": self.stat, "variant": self.variant, "features": list(self.features),
                "first_test_season": self.first_test_season, "last_season": self.last_season,
                "model_type": self.model_type, "params": dict(self.params)}

    def canonical_json(self) -> str:
        return json.dumps(self.canonical_dict(), sort_keys=True, separators=(",", ":"))

    @property
    def spec_hash(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()

    @property
    def model_key(self) -> str:
        return "lab_" + self.spec_hash[:16]

    def to_model_def(self, key: Optional[str] = None) -> ModelDef:
        return ModelDef(
            key=key or self.model_key, sport=self.sport, variant=self.variant, target=self.target,
            kind="pipeline", feature_keys=tuple(self.features),
            recipe={"family": self.model_type, "model_type": self.model_type,
                    "params": dict(self.params), "spec_version": SPEC_VERSION},
            first_train_season=FIRST_TRAIN[self.sport], first_test_season=self.first_test_season)


# ---- validation ----

def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _check_params(model_type: str, params: Any) -> None:
    if not isinstance(params, Mapping):
        raise SpecError("param_type", "params")
    bounds = PARAM_BOUNDS[model_type]
    for name in params:
        if name not in bounds:
            raise SpecError("unknown_param", "params")
    for name, value in params.items():
        typ, lo, hi, _default = bounds[name]
        field = f"params.{name}"
        ok = _is_int(value) if typ is int else _is_num(value)
        if not ok:
            raise SpecError("param_type", field)
        if not (lo <= value <= hi):
            raise SpecError("param_out_of_range", field)


def validate_spec(raw: Any) -> ExperimentSpec:
    """Validate a raw dict (API body or stored spec_json) and return the canonical spec. Raises SpecError."""
    if not isinstance(raw, Mapping):
        raise SpecError("param_type", "spec")
    if any(k not in _FIELDS for k in raw):
        raise SpecError("unknown_field", "spec")
    if raw.get("spec_version", SPEC_VERSION) != SPEC_VERSION or isinstance(raw.get("spec_version"), bool):
        raise SpecError("unsupported_version", "spec_version")

    sport = raw.get("sport")
    if not isinstance(sport, str) or sport not in SPORTS:
        raise SpecError("unknown_sport", "sport")
    target = raw.get("target")
    if not isinstance(target, str) or target not in TARGETS:
        raise SpecError("unknown_target", "target")
    info = TARGETS[target]
    ensure_entity_catalog(info.entity)
    if sport not in info.sports or info.entity not in ENTITY_CATALOGS:
        raise SpecError("target_unavailable", "target")

    stat = raw.get("stat")
    if info.entity == "player":
        if stat is None:
            raise SpecError("stat_required", "stat")
        if not isinstance(stat, str) or stat not in PLAYER_STATS[sport]:
            raise SpecError("stat_invalid", "stat")
    elif stat is not None:
        raise SpecError("stat_invalid", "stat")

    variant = raw.get("variant")
    if not isinstance(variant, str) or variant not in VARIANTS:
        raise SpecError("unknown_variant", "variant")

    features = raw.get("features")
    if not isinstance(features, (list, tuple)) or not all(isinstance(f, str) for f in features):
        raise SpecError("param_type", "features")
    if len(features) > MAX_FEATURES:
        raise SpecError("too_many_features", "features")
    if len(features) == 0:
        raise SpecError("too_few_features", "features")
    if len(set(features)) != len(features):
        raise SpecError("duplicate_feature", "features")
    defs = ENTITY_CATALOGS[info.entity]()
    for key in features:
        d = defs.get(key)
        if d is None:
            raise SpecError("unknown_feature", "features")
        if not feature_fits_sport(d, sport):
            raise SpecError("feature_sport_mismatch", "features")
        if variant == "performance" and d.uses_market:
            raise SpecError("market_in_performance", "features")
    if variant == "blended" and not any(defs[k].uses_market for k in features):
        raise SpecError("blended_needs_market", "features")

    model_type = raw.get("model_type")
    if not isinstance(model_type, str) or model_type not in allowed_model_types(target):
        raise SpecError("model_type_mismatch", "model_type")
    _check_params(model_type, raw.get("params", {}))

    first = raw.get("first_test_season")
    last = raw.get("last_season")
    if not _is_int(first):
        raise SpecError("param_type", "first_test_season")
    if last is not None and not _is_int(last):
        raise SpecError("param_type", "last_season")
    if first < MIN_FIRST_TEST[sport] or first > MAX_SEASON:
        raise SpecError("seasons_out_of_range", "first_test_season")
    if last is not None:
        if last < first or last > MAX_SEASON:
            raise SpecError("seasons_out_of_range", "last_season")
        if last - first + 1 > MAX_SPAN:
            raise SpecError("season_span_too_long", "last_season")

    return ExperimentSpec.model_validate({
        "spec_version": SPEC_VERSION, "sport": sport, "target": target, "stat": stat, "variant": variant,
        "features": list(features), "first_test_season": first, "last_season": last,
        "model_type": model_type, "params": dict(raw.get("params", {}))})
