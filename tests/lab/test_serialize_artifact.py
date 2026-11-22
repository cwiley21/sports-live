import json
import pathlib

import numpy as np
import pandas as pd
import pytest

from src.lab import serialize
from src.lab.pipelines import MODEL_BUILDERS, build_pipeline

LINEAR = [m for m in MODEL_BUILDERS if m != "lightgbm"]
from src.lab.serialize import (MAX_ARTIFACT_BYTES, ArtifactError, build_artifact, predict_artifact,
                               verify_artifact, verify_replay)


def _fit(mt):
    rng = np.random.default_rng(1)
    X = pd.DataFrame(rng.normal(size=(150, 5)), columns=list("abcde"))
    X.iloc[3, 2] = np.nan
    y = X["a"] * 2 - X["b"] + rng.normal(size=150)
    kind = MODEL_BUILDERS[mt][1]
    yy = (y > 0).astype(int).to_numpy() if kind == "binary" else y.to_numpy()
    return build_pipeline(mt, {}, kind).fit(X, yy), X, kind


def _env(mt="ridge"):
    pipe, X, kind = _fit(mt)
    return build_artifact(pipe, mt, kind, list(X.columns), len(X), "h" * 8), pipe, X


@pytest.mark.parametrize("mt", LINEAR)
def test_replay_matches(mt):
    env, pipe, X = _env(mt)
    assert env["format_version"] == 1
    assert len(json.dumps(env)) < MAX_ARTIFACT_BYTES
    Xn = X.copy()
    Xn.iloc[7, 0] = np.nan
    assert verify_replay(env, pipe, Xn, 1e-9)
    assert json.loads(json.dumps(env)) == env


def _refuse(env):
    with pytest.raises(ArtifactError) as e:
        verify_artifact(env)
    assert str(e.value) == "artifact refused"


def test_refuse_bad_checksum():
    env, *_ = _env()
    env["checksum"] = "0" * 64
    _refuse(env)


def test_refuse_reordered_features():
    env, *_ = _env()
    env["features"] = list(reversed(env["features"]))
    _refuse(env)


def test_refuse_unknown_type_even_with_valid_checksum():
    env, *_ = _env()
    env["model_type"] = "mystery"
    env["checksum"] = serialize._checksum(env)
    _refuse(env)


def test_refuse_missing_key():
    env, *_ = _env()
    del env["payload"]
    _refuse(env)


def _raw_checksum(env):
    """The checksum without canonicalization, so a refused value can still carry a matching checksum."""
    import hashlib
    body = {k: v for k, v in env.items() if k != "checksum"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def test_refuse_non_finite():
    env, *_ = _env()
    env["payload"]["coefficients"][0] = float("nan")
    with pytest.raises(ArtifactError):
        serialize._checksum(env)
    env["checksum"] = _raw_checksum(env)
    _refuse(env)


@pytest.mark.parametrize("value", [1e16, -2.5e17, 1e300])
def test_refuse_a_float_jsonb_would_print_as_an_integer(value):
    env, *_ = _env()
    env["payload"]["coefficients"][1] = value
    env["checksum"] = _raw_checksum(env)
    _refuse(env)


def _lasso_with_zeroed_coefficients():
    rng = np.random.default_rng(1)
    X = pd.DataFrame(rng.normal(size=(200, 4)), columns=list("abcd"))
    y = X["a"] * 0.8 - X["b"] * 0.3 + rng.normal(scale=0.5, size=200)
    pipe = build_pipeline("lasso", {"alpha": 0.2}, "continuous").fit(X, y.to_numpy())
    return pipe, X


def test_negative_zero_coefficients_are_stored_as_plain_zero():
    pipe, X = _lasso_with_zeroed_coefficients()
    coef = pipe.named_steps["model"].coef_
    assert any(c == 0.0 and np.signbit(c) for c in coef)       # coordinate descent really emits -0.0 here
    env = build_artifact(pipe, "lasso", "continuous", list(X.columns), len(X), "h" * 8)
    assert not any(np.signbit(c) for c in env["payload"]["coefficients"] if c == 0.0)
    assert '-0.0,' not in json.dumps(env) and '-0.0]' not in json.dumps(env)
    assert verify_replay(env, pipe, X, 1e-12)


def test_checksum_ignores_the_sign_of_zero_so_either_form_verifies():
    env, *_ = _env()
    env["payload"]["coefficients"][0] = 0.0
    env["checksum"] = serialize._checksum(env)
    signed = json.loads(json.dumps(env))
    signed["payload"]["coefficients"][0] = -0.0
    assert verify_artifact(signed) is signed
    assert serialize._checksum(signed) == env["checksum"]


def test_artifact_round_trips_through_a_postgres_jsonb_column(lab_db):
    """-0.0 does not survive JSONB (numeric has no negative zero); the stored envelope must still verify."""
    from sqlalchemy import text

    from src.models import LabRun

    assert lab_db.execute(text("SELECT CAST('[-0.0]' AS jsonb)::text")).scalar() == "[0.0]"
    pipe, X = _lasso_with_zeroed_coefficients()
    env = build_artifact(pipe, "lasso", "continuous", list(X.columns), len(X), "h" * 8)
    # store the envelope with the raw fitted coefficients (signed zeros included), as a pre-fix writer would have
    stored = json.loads(json.dumps(env))
    stored["payload"]["coefficients"] = [float(c) for c in pipe.named_steps["model"].coef_]
    assert any(c == 0.0 and np.signbit(c) for c in stored["payload"]["coefficients"])
    row = LabRun(kind="backtest", model_key="spec_roundtrip", spec_hash="h" * 8, status="done",
                 created_by="user:1", metrics_json={"artifact": stored})
    lab_db.add(row)
    lab_db.commit()
    rid = int(row.id)
    lab_db.expire_all()
    back = lab_db.execute(text("SELECT metrics_json FROM lab_runs WHERE id = :id"), {"id": rid}).scalar()["artifact"]
    zeros = [c for c in back["payload"]["coefficients"] if c == 0.0]
    assert zeros and not any(np.signbit(c) for c in zeros)    # the round trip really dropped the sign
    assert verify_artifact(back) is back
    assert np.allclose(predict_artifact(back, X), pipe.predict(X), atol=1e-12)
    assert verify_replay(back, pipe, X, 1e-12)


def test_refuse_oversize():
    env, *_ = _env()
    env["spec_hash"] = "x" * (MAX_ARTIFACT_BYTES + 1)
    env["checksum"] = serialize._checksum(env)
    _refuse(env)


def test_predict_refuses_wrong_columns():
    env, pipe, X = _env()
    with pytest.raises(ArtifactError):
        predict_artifact(env, X[list(reversed(X.columns))])


def test_no_unsafe_serializers():
    root = pathlib.Path(serialize.__file__).parent
    for name in ("serialize.py", "pipelines.py", "interpret.py"):
        text = (root / name).read_text(encoding="utf-8")
        imports = [ln for ln in text.splitlines() if ln.lstrip().startswith(("import ", "from "))]
        assert not any(w in ln for ln in imports for w in ("pickle", "joblib", "dill"))


def _lgbm(kind="binary", n=400, k=24, params=None, seed=5):
    rng = np.random.default_rng(seed)
    X = pd.DataFrame(rng.normal(size=(n, k)), columns=[f"f{i}" for i in range(k)])
    X.iloc[2, 3] = np.nan
    s = X["f0"] * X["f1"] + X["f2"] + rng.normal(size=n)
    y = (s > 0).astype(int).to_numpy() if kind == "binary" else s.to_numpy()
    pipe = build_pipeline("lightgbm", params or {"n_estimators": 30, "num_leaves": 7}, kind).fit(X, y)
    return pipe, X


@pytest.mark.parametrize("kind", ["binary", "continuous"])
def test_lightgbm_replay(kind):
    pytest.importorskip("lightgbm")
    pipe, X = _lgbm(kind)
    env = build_artifact(pipe, "lightgbm", kind, list(X.columns), len(X))
    assert set(env["payload"]) == {"model_string", "num_trees"}
    Xn = X.copy()
    Xn.iloc[9, 0] = np.nan
    assert verify_replay(env, pipe, Xn, 1e-7)


def test_lightgbm_tampered_model_string_refused_before_parse(monkeypatch):
    lightgbm = pytest.importorskip("lightgbm")
    pipe, X = _lgbm()
    env = build_artifact(pipe, "lightgbm", "binary", list(X.columns), len(X))
    env["payload"]["model_string"] += "\n"

    def boom(*a, **k):
        raise AssertionError("Booster constructed")

    monkeypatch.setattr(lightgbm, "Booster", boom)
    with pytest.raises(ArtifactError):
        predict_artifact(env, X)


def test_lightgbm_size_bound():
    pytest.importorskip("lightgbm")
    # worst case the spec allows: 400 trees, 63 leaves, 24 features, smallest min_child_samples
    pipe, X = _lgbm("continuous", n=3000, params={"n_estimators": 400, "num_leaves": 63, "max_depth": 8,
                                                  "min_child_samples": 5, "learning_rate": 0.3})
    env = build_artifact(pipe, "lightgbm", "continuous", list(X.columns), len(X))
    assert serialize._size(env) <= MAX_ARTIFACT_BYTES
    env["spec_hash"] = "x" * MAX_ARTIFACT_BYTES
    env["checksum"] = serialize._checksum(env)
    _refuse(env)


def test_lightgbm_oversize_build_refused(monkeypatch):
    pytest.importorskip("lightgbm")
    pipe, X = _lgbm()
    monkeypatch.setattr(serialize, "MAX_ARTIFACT_BYTES", 1000)
    with pytest.raises(ArtifactError):
        build_artifact(pipe, "lightgbm", "binary", list(X.columns), len(X))
