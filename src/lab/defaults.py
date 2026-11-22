"""The default NFL game-winner model set, as configuration (R-02, D-09, R-04, R-08).

A model is a `ModelDef`, not code. Adding a spread or total model later is a new entry here (a different
`target` and a pipeline family such as 'ridge'), not a redesign of the backtest.

Keys are final (other plans store them): see the entries below.

  nfl_gw_matchup_perf   performance  kind 'matchup'   the matchup engine; the model the outlook shows
  nfl_gw_logit_perf     performance  kind 'pipeline'  L2 logistic on six features, C = 1.0 (untuned)
  nfl_gw_logit_wx_perf  performance  kind 'pipeline'  same plus forecast weather columns, trains on 2022 and
                                                      later, reported separately from 2023 (R-04). Only
                                                      live-captured T-24h/T-3h forecasts count, so a backtest
                                                      has almost no weather: see the recipe note
  nfl_gw_blended        blended      kind 'blend'     opening-line probability nudged by the matchup model;
                                                      live only: no historical opening lines exist (R-08)
  nba_gw_logit_perf     performance  kind 'pipeline'  L2 logistic on six NBA features (Elo, net rating, rest),
                                                      C = 1.0 (untuned); walk-forward from the 2019 season

Learner note (variant). 'performance' models never see a market price as an input. The one 'blended'
model does see the OPENING line (known well before kickoff), never the closing line, which stays a
benchmark only (D-09). The checks at the bottom of this module enforce that at import time.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any, Mapping, Optional

from src.lab.pregame.catalog import CATALOG

SPORT_NFL = "nfl"
SPORT_NBA = "nba"
TARGET_HOME_WIN = "home_win"
KINDS = ("matchup", "pipeline", "blend")
OPENING_KEY = "opening_home_no_vig"


class NoHistoryError(Exception):
    """A backtest was requested for a model that has no historical inputs (the blended model)."""


@dataclass(frozen=True)
class ModelDef:
    key: str
    sport: str
    variant: str                     # 'performance' | 'blended'
    target: str                      # 'home_win' (spread and total targets are future ModelDefs)
    kind: str                        # 'matchup' | 'pipeline' | 'blend'
    feature_keys: tuple              # keys in the pregame catalog
    recipe: Mapping[str, Any] = field(default_factory=dict)  # hyperparameters only; plain JSON values
    live_only: bool = False
    first_train_season: Optional[int] = None  # earliest season a training row may come from
    first_test_season: Optional[int] = None   # floor for the first reported season (None: the setting)

    def to_json(self) -> dict:
        data = asdict(self)
        data["feature_keys"] = list(self.feature_keys)
        data["recipe"] = dict(self.recipe)
        return data

    @property
    def spec_hash(self) -> str:
        return spec_hash(self)


def spec_hash(model: ModelDef) -> str:
    """sha256 of the canonical JSON of the definition (sorted keys, no spaces): the same def, the same hash."""
    canonical = json.dumps(model.to_json(), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


_LOGIT_FEATURES = ("elo_diff", "matchup_margin_pred", "rest_diff", "div_game",
                   "roll_off_epa_l5_diff", "roll_def_epa_l5_diff")
_WEATHER_FEATURES = ("wx_temp_f", "wx_wind_mph", "wx_precip_prob", "wx_indoor")
_FIRST_DATA_SEASON = 2016  # nflverse plays start here; Elo itself is seeded from 1999 schedule results


def _nfl(key: str, **kw) -> ModelDef:
    return ModelDef(key=key, sport=SPORT_NFL, target=TARGET_HOME_WIN, **kw)


def _nba(key: str, **kw) -> ModelDef:
    return ModelDef(key=key, sport=SPORT_NBA, target=TARGET_HOME_WIN, **kw)


DEFAULT_MODELS: dict[str, ModelDef] = {m.key: m for m in (
    _nfl("nfl_gw_matchup_perf", variant="performance", kind="matchup",
         feature_keys=("matchup_margin_pred",),
         recipe={"family": "ridge_epa_matchup", "note": "p_home and margin from the stored weekly ridge fit"},
         first_train_season=_FIRST_DATA_SEASON),
    _nfl("nfl_gw_logit_perf", variant="performance", kind="pipeline",
         feature_keys=_LOGIT_FEATURES,
         recipe={"family": "logistic", "C": 1.0, "l1": False, "note": "C untuned (documented default)"},
         first_train_season=_FIRST_DATA_SEASON),
    _nfl("nfl_gw_logit_wx_perf", variant="performance", kind="pipeline",
         feature_keys=_LOGIT_FEATURES + _WEATHER_FEATURES,
         recipe={"family": "logistic", "C": 1.0, "l1": False,
                 "note": ("weather columns use only forecasts captured live at T-24h or T-3h; historical backfill "
                          "rows are reference only, so backtests mostly see no weather (see feature_coverage "
                          "in the backtest summary) and measure little beyond the plain logistic plus an "
                          "indoor flag")},
         first_train_season=2022, first_test_season=2023),
    _nfl("nfl_gw_blended", variant="blended", kind="blend",
         feature_keys=(OPENING_KEY, "matchup_margin_pred"),
         recipe={"family": "logit_blend", "beta_prior": 0.25, "beta_min_rows": 150,
                 "note": "p = sigmoid(logit(p_open) + beta * (logit(p_matchup) - logit(p_open)))"},
         live_only=True),
    _nba("nba_gw_logit_perf", variant="performance", kind="pipeline",
         feature_keys=("nba_elo_diff", "nba_net_rtg_season_diff", "nba_net_rtg_l10_diff", "nba_rest_diff",
                       "nba_b2b_home", "nba_b2b_away"),
         recipe={"family": "logistic", "C": 1.0, "l1": False,
                 "note": "C untuned (documented default); basic general NBA model"},
         first_train_season=2017, first_test_season=2019),
)}


def get_model(key: str) -> ModelDef:
    """The definition for a key; ValueError for anything not in the registry (never echo user text back)."""
    try:
        return DEFAULT_MODELS[key]
    except (KeyError, TypeError):
        raise ValueError("unknown model key") from None


def _validate(models: Mapping[str, ModelDef]) -> None:
    for key, m in models.items():
        assert key == m.key, f"registry key {key!r} does not match its definition"
        assert m.kind in KINDS, f"{key}: unknown kind {m.kind!r}"
        for fk in m.feature_keys:
            assert fk in CATALOG, f"{key}: feature {fk!r} is not in the pregame catalog"
        market = [fk for fk in m.feature_keys if CATALOG[fk].uses_market]
        if m.variant == "performance":
            assert not market, f"{key}: a performance model may not use market features {market}"
        if OPENING_KEY in m.feature_keys:
            assert m.variant == "blended" and m.live_only, f"{key}: only the live-only blended model may use {OPENING_KEY}"
        assert m.live_only == (m.kind == "blend"), f"{key}: live_only must match the blend kind"


_validate(DEFAULT_MODELS)
