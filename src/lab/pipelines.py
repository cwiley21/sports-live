"""Model pipelines, built as configuration (R-02, R-11).

Learner notes
-------------
* `Pipeline([imputer, scaler, model])` bundles the preprocessing and the model into one object. Calling
  `fit(X_train, y_train)` fits EVERY step on the training rows only, and `predict` re-applies those same
  fitted steps to new rows. Fitting a scaler on all the data would leak the test set's mean and spread
  into training, which is why the scaler lives inside the pipeline and the pipeline is refit per fold.
* `l1_ratio` replaces the deprecated penalty-name argument of LogisticRegression: 0.0 is an L2 (ridge-style)
  penalty that shrinks every coefficient, 1.0 is an L1 (lasso-style) penalty that can zero some out.
  `C` is the INVERSE of the penalty strength: a smaller C is a stronger penalty.
* Imputation (deviation from R-11's literal `Pipeline(StandardScaler, model)`): a median imputer is the first
  step because some features are legitimately missing (rolling windows early in a season, weather for indoor
  stadiums or games with no forecast). It is fit inside each training fold like the scaler, so it never sees
  a test value. Without it sklearn would raise on the first NaN. `keep_empty_features=True` keeps a column that
  is entirely missing in a training fold (it becomes a constant 0) so coefficient names always line up with
  the feature list, instead of the column silently disappearing.
"""
from __future__ import annotations

from typing import Callable

from sklearn.impute import SimpleImputer
from sklearn.linear_model import ElasticNet, Lasso, LinearRegression, LogisticRegression, Ridge
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler


# saga visits rows in a random order; a fixed seed makes a backtest reproduce to the last digit (R-09).
RANDOM_STATE = 20261113


def make_pipeline_logistic(l1: bool = False, C: float = 1.0) -> Pipeline:
    """Median imputer, standard scaler, then a regularised logistic regression (home win)."""
    return Pipeline([
        ("imputer", SimpleImputer(strategy="median", keep_empty_features=True)),
        ("scaler", StandardScaler()),
        ("model", LogisticRegression(solver="saga", l1_ratio=1.0 if l1 else 0.0, C=C, max_iter=5000,
                                      random_state=RANDOM_STATE)),
    ])


def make_pipeline_ridge(alpha: float = 1.0) -> Pipeline:
    """Median imputer, standard scaler, then ridge regression (continuous targets: margin, total)."""
    return Pipeline([
        ("imputer", SimpleImputer(strategy="median", keep_empty_features=True)),
        ("scaler", StandardScaler()),
        ("model", Ridge(alpha=alpha)),
    ])


# Keyed by ModelDef.recipe["family"], so a new model is a new registry entry, not new code paths.
PIPELINES: dict[str, Callable[..., Pipeline]] = {
    "logistic": make_pipeline_logistic,
    "ridge": make_pipeline_ridge,
}


# ---------------------------------------------------------------------------
# spec-driven builders (plan 15.1-13): one builder per ExperimentSpec model_type
# ---------------------------------------------------------------------------

def _prefix() -> list:
    return [("imputer", SimpleImputer(strategy="median", keep_empty_features=True)),
            ("scaler", StandardScaler())]


def _logistic(params: dict) -> Pipeline:
    return Pipeline(_prefix() + [("model", LogisticRegression(
        solver="saga", l1_ratio=float(params.get("l1_ratio", 0.0)), C=float(params.get("C", 1.0)),
        max_iter=5000, random_state=RANDOM_STATE))])


def _linear(params: dict) -> Pipeline:
    return Pipeline(_prefix() + [("model", LinearRegression())])


def _ridge(params: dict) -> Pipeline:
    return Pipeline(_prefix() + [("model", Ridge(alpha=float(params.get("alpha", 1.0))))])


def _lasso(params: dict) -> Pipeline:
    return Pipeline(_prefix() + [("model", Lasso(alpha=float(params.get("alpha", 0.01)), max_iter=20000,
                                                 random_state=RANDOM_STATE))])


def _elastic_net(params: dict) -> Pipeline:
    return Pipeline(_prefix() + [("model", ElasticNet(
        alpha=float(params.get("alpha", 0.1)), l1_ratio=float(params.get("l1_ratio", 0.5)),
        max_iter=20000, random_state=RANDOM_STATE))])


def _lightgbm_model(params: dict, target_kind: str):
    """LightGBM estimator, imported lazily so the module imports without the package."""
    try:
        import lightgbm
    except ImportError:
        raise ValueError("lightgbm is not available") from None
    cls = lightgbm.LGBMClassifier if target_kind == "binary" else lightgbm.LGBMRegressor
    return cls(
        n_estimators=int(params.get("n_estimators", 100)), learning_rate=float(params.get("learning_rate", 0.05)),
        num_leaves=int(params.get("num_leaves", 15)), max_depth=int(params.get("max_depth", 4)),
        min_child_samples=int(params.get("min_child_samples", 20)),
        random_state=RANDOM_STATE, n_jobs=1, deterministic=True, force_row_wise=True, verbose=-1)


# model_type -> (builder, the one target kind it fits); lightgbm fits either kind (see build_pipeline)
MODEL_BUILDERS: dict[str, tuple[Callable[[dict], Pipeline], str]] = {
    "logistic": (_logistic, "binary"),
    "linear": (_linear, "continuous"),
    "ridge": (_ridge, "continuous"),
    "lasso": (_lasso, "continuous"),
    "elastic_net": (_elastic_net, "continuous"),
    "lightgbm": (None, "any"),
}


def build_pipeline(model_type: str, params: dict, target_kind: str) -> Pipeline:
    """A fresh, unfitted pipeline for an ExperimentSpec model_type (fixed messages, no caller text echoed)."""
    entry = MODEL_BUILDERS.get(model_type) if isinstance(model_type, str) else None
    if entry is None:
        raise ValueError("unknown model type")
    builder, kind = entry
    if model_type == "lightgbm":
        if target_kind not in ("binary", "continuous"):
            raise ValueError("model type does not fit the target kind")
        return Pipeline(_prefix() + [("model", _lightgbm_model(dict(params or {}), target_kind))])
    if target_kind != kind:
        raise ValueError("model type does not fit the target kind")
    return builder(dict(params or {}))
