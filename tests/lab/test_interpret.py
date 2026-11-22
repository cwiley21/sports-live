import numpy as np
import pandas as pd

from src.lab.interpret import CALIBRATION_BINS, calibration_table, explain_model
from src.lab.metrics import calibration_bins
from src.lab.pipelines import build_pipeline
from src.lab.serialize import build_artifact


def test_explain_linear_in_feature_order():
    rng = np.random.default_rng(2)
    X = pd.DataFrame(rng.normal(size=(100, 3)), columns=["z", "y", "x"])
    pipe = build_pipeline("ridge", {}, "continuous").fit(X, X["z"] * 3)
    env = build_artifact(pipe, "ridge", "continuous", list(X.columns), 100)
    out = explain_model(env)
    assert out["method"].startswith("signed coefficient on standardized features")
    assert [i["feature"] for i in out["items"]] == ["z", "y", "x"]
    assert out["items"][0]["value"] > abs(out["items"][1]["value"])
    assert "intercept" in out


def test_calibration_table_reuses_metrics():
    rng = np.random.default_rng(3)
    p = rng.uniform(size=200)
    y = (rng.uniform(size=200) < p).astype(int)
    assert CALIBRATION_BINS == 10
    assert calibration_table(y, p) == calibration_bins(y, p, n_bins=10)


def test_explain_lightgbm_gain_normalized():
    import pytest
    pytest.importorskip("lightgbm")
    rng = np.random.default_rng(4)
    X = pd.DataFrame(rng.normal(size=(300, 4)), columns=list("abcd"))
    y = X["a"] * 3 + rng.normal(size=300) * 0.1
    pipe = build_pipeline("lightgbm", {"n_estimators": 30, "num_leaves": 7}, "continuous").fit(X, y)
    env = build_artifact(pipe, "lightgbm", "continuous", list(X.columns), 300)
    out = explain_model(env)
    assert out["method"] == "gain importance (total split gain), normalized to sum to 1"
    assert [i["feature"] for i in out["items"]] == list("abcd")
    assert abs(sum(i["value"] for i in out["items"]) - 1.0) < 1e-9
    assert out["items"][0]["value"] > 0.5


def test_explain_lightgbm_constant_model_zeros():
    import pytest
    pytest.importorskip("lightgbm")
    X = pd.DataFrame(np.random.default_rng(1).normal(size=(60, 3)), columns=list("abc"))
    pipe = build_pipeline("lightgbm", {"n_estimators": 10}, "continuous").fit(X, np.ones(60))
    env = build_artifact(pipe, "lightgbm", "continuous", list(X.columns), 60)
    assert all(i["value"] == 0.0 for i in explain_model(env)["items"])
