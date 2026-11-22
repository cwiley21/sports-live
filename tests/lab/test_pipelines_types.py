import numpy as np
import pandas as pd
import pytest

from src.lab.pipelines import MODEL_BUILDERS, build_pipeline, make_pipeline_logistic

LINEAR = [m for m in MODEL_BUILDERS if m != "lightgbm"]


def _data(n=120, k=4, seed=0):
    rng = np.random.default_rng(seed)
    X = pd.DataFrame(rng.normal(size=(n, k)), columns=[f"f{i}" for i in range(k)])
    y_c = X.iloc[:, 0] * 2 + rng.normal(size=n)
    return X, (y_c > 0).astype(int).to_numpy(), y_c.to_numpy()


def test_logistic_steps_and_l1_ratio_endpoints():
    X, yb, _ = _data()
    pipe = build_pipeline("logistic", {"C": 0.5, "l1_ratio": 0.5}, "binary")
    assert [n for n, _ in pipe.steps] == ["imputer", "scaler", "model"]
    for l1, ratio in ((False, 0.0), (True, 1.0)):
        a = build_pipeline("logistic", {"C": 0.5, "l1_ratio": ratio}, "binary").fit(X, yb)
        b = make_pipeline_logistic(l1=l1, C=0.5).fit(X, yb)
        assert np.allclose(a.predict_proba(X), b.predict_proba(X))


@pytest.mark.parametrize("mt,params", [("linear", {}), ("ridge", {"alpha": 2.0}), ("lasso", {"alpha": 0.01}),
                                       ("elastic_net", {"alpha": 0.1, "l1_ratio": 0.5})])
def test_continuous_builders_fit(mt, params):
    X, _, yc = _data()
    pipe = build_pipeline(mt, params, "continuous").fit(X, yc)
    assert pipe.predict(X).shape == (len(X),)


@pytest.mark.parametrize("mt,kind", [("nope", "binary"), ("logistic", "continuous"), ("ridge", "binary")])
def test_bad_combinations_raise_fixed_message(mt, kind):
    with pytest.raises(ValueError) as e:
        build_pipeline(mt, {}, kind)
    assert str(e.value) in ("unknown model type", "model type does not fit the target kind")


@pytest.mark.parametrize("mt", LINEAR)
def test_fit_scope_uses_training_medians(mt):
    X, yb, yc = _data()
    X = X.copy()
    X.iloc[5, 1] = np.nan
    X.iloc[100, 1] = np.nan
    train, test = X.iloc[:80], X.iloc[80:]
    kind = MODEL_BUILDERS[mt][1]
    y = yb if kind == "binary" else yc
    pipe = build_pipeline(mt, {}, kind).fit(train, y[:80])
    stats = pipe.named_steps["imputer"].statistics_
    assert np.allclose(stats, train.median().to_numpy())
    assert not np.allclose(stats, test.median().to_numpy())


@pytest.mark.parametrize("kind", ["binary", "continuous"])
def test_lightgbm_builder_deterministic(kind):
    pytest.importorskip("lightgbm")
    X, yb, yc = _data()
    y = yb if kind == "binary" else yc
    params = {"n_estimators": 20, "num_leaves": 7, "max_depth": 3}
    pipe = build_pipeline("lightgbm", params, kind)
    model = pipe.named_steps["model"]
    assert type(model).__name__ == ("LGBMClassifier" if kind == "binary" else "LGBMRegressor")
    p = model.get_params()
    assert (p["n_jobs"], p["deterministic"], p["force_row_wise"], p["verbose"]) == (1, True, True, -1)
    a = pipe.fit(X, y)
    b = build_pipeline("lightgbm", params, kind).fit(X, y)
    pred = (lambda m: m.predict_proba(X)[:, 1]) if kind == "binary" else (lambda m: m.predict(X))
    assert np.array_equal(pred(a), pred(b))


def test_lightgbm_lazy_import(monkeypatch):
    import builtins
    real = builtins.__import__

    def fake(name, *a, **k):
        if name == "lightgbm":
            raise ImportError("no")
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fake)
    with pytest.raises(ValueError) as e:
        build_pipeline("lightgbm", {}, "binary")
    assert str(e.value) == "lightgbm is not available"
