"""Pipelines fit their imputer and scaler on training rows only, and use no deprecated arguments."""
import warnings

import numpy as np
import pandas as pd
from sklearn.impute import SimpleImputer
from sklearn.preprocessing import StandardScaler

from src.lab.pipelines import PIPELINES, make_pipeline_logistic, make_pipeline_ridge
from src.lab.walk_forward import walk_forward_folds


def _data(n_weeks: int = 6, per_week: int = 4):
    rng = np.random.default_rng(3)
    rows = []
    for w in range(1, n_weeks + 1):
        for g in range(per_week):
            rows.append({"season": 2024, "week": w,
                         "kickoff_utc": pd.Timestamp("2024-09-08 17:00", tz="UTC") + pd.Timedelta(days=7 * (w - 1), minutes=g)})
    games = pd.DataFrame(rows)
    # the mean of x drifts upward over time, so train-only and all-rows means differ clearly
    x = rng.normal(size=len(games)) + np.arange(len(games)) * 0.5
    X = pd.DataFrame({"a": x, "b": rng.normal(size=len(games))})
    X.loc[2, "b"] = np.nan  # a legitimately missing value the imputer must handle
    y = (rng.normal(size=len(games)) + 0.1 * X["a"] > 0.5).astype(int)
    y.iloc[:2] = [0, 1]  # both classes present in the earliest training rows
    return games, X, y


def test_pipeline_construction_uses_no_deprecated_arguments():
    with warnings.catch_warnings():
        warnings.simplefilter("error", FutureWarning)
        warnings.simplefilter("error", DeprecationWarning)
        games, X, y = _data()
        for l1 in (False, True):
            pipe = make_pipeline_logistic(l1=l1, C=0.5)
            model = pipe.named_steps["model"]
            assert model.l1_ratio == (1.0 if l1 else 0.0)
            pipe.fit(X.iloc[:16], y.iloc[:16])
            pipe.predict_proba(X.iloc[16:])
        make_pipeline_ridge(alpha=2.0).fit(X.iloc[:16].fillna(0), y.iloc[:16].astype(float))


def test_registry_is_configuration():
    assert set(PIPELINES) == {"logistic", "ridge"}
    assert PIPELINES["logistic"] is make_pipeline_logistic


def test_imputer_and_scaler_see_only_training_rows_in_every_fold(monkeypatch):
    games, X, y = _data()
    seen = {"imputer": [], "scaler": []}
    imputer_fit, scaler_fit = SimpleImputer.fit, StandardScaler.fit

    def spy_imputer(self, data, y=None, **kw):
        seen["imputer"].append(data.copy())
        return imputer_fit(self, data, y, **kw)

    def spy_scaler(self, data, y=None, **kw):
        seen["scaler"].append((np.asarray(data).copy(), data.index.copy() if hasattr(data, "index") else None))
        return scaler_fit(self, data, y, **kw)

    monkeypatch.setattr(SimpleImputer, "fit", spy_imputer)
    monkeypatch.setattr(StandardScaler, "fit", spy_scaler)

    n_fits = 0
    for fold in walk_forward_folds(games, 2024):
        if len(fold.train_idx) < 6 or y.iloc[fold.train_idx].nunique() < 2:
            continue
        seen["imputer"].clear()
        seen["scaler"].clear()
        pipe = make_pipeline_logistic()
        pipe.fit(X.iloc[fold.train_idx], y.iloc[fold.train_idx])
        pipe.predict_proba(X.iloc[fold.test_idx])
        n_fits += 1

        assert len(seen["imputer"]) == 1 and len(seen["scaler"]) == 1  # predict never refits
        imputed = seen["imputer"][0]
        assert isinstance(imputed, pd.DataFrame)
        assert set(imputed.index) <= set(fold.train_idx)
        assert not set(imputed.index) & set(fold.test_idx)
        assert len(imputed) == len(fold.train_idx)

        scaler = pipe.named_steps["scaler"]
        train_mean = X.iloc[fold.train_idx]["a"].mean()
        np.testing.assert_allclose(scaler.mean_[0], train_mean)
        assert scaler.n_samples_seen_ == len(fold.train_idx)
        assert abs(scaler.mean_[0] - X["a"].mean()) > 1e-6  # differs from the full-data mean
    assert n_fits >= 3
