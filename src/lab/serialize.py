"""Frozen model artifacts as bounded, versioned, checksummed JSON (R-12, T-15.1-57).

Internally generated artifacts only: nothing here is ever accepted from a request. pickle, joblib and dill
are never used. The envelope holds plain numbers (feature order, imputer medians, scaler mean and scale,
model payload) so a prediction can be replayed in numpy from the stored row alone.

Public interface: build_artifact, predict_artifact, verify_artifact, verify_replay, ArtifactError,
FORMAT_VERSION, MAX_ARTIFACT_BYTES.
"""
from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Sequence

import numpy as np

from src.lab.predict import json_safe

FORMAT_VERSION = 1
# 1 MB cannot hold the spec-maximum LightGBM model (400 trees x 63 leaves measures about 2.5 MB), so 4 MB.
MAX_ARTIFACT_BYTES = 4_000_000
LINEAR_TYPES = ("logistic", "linear", "ridge", "lasso", "elastic_net")
KNOWN_TYPES = LINEAR_TYPES + ("lightgbm",)
TARGET_KINDS = ("binary", "continuous")
_KEYS = {"format_version", "model_type", "target_kind", "features", "n_train", "spec_hash",
         "preprocess", "payload", "checksum"}
# Envelopes are stored in JSONB columns (lab_runs.metrics_json, model_versions.artifact_json). JSONB numbers are
# `numeric`: it has no negative zero (-0.0 reads back as 0.0) and prints a float of 1e16 or more as an integer,
# so either would change the json.dumps text the checksum hashes. Floats are therefore canonicalized (sign of
# zero dropped) before hashing and storing, and magnitudes at or above MAX_ABS_FLOAT are refused.
MAX_ABS_FLOAT = 1e16


class ArtifactError(ValueError):
    """A refused artifact. The message is fixed and never echoes artifact content."""

    def __init__(self, message: str = "artifact refused"):
        super().__init__(message)


def _canon(value: Any) -> Any:
    """JSONB-stable copy: -0.0 becomes 0.0; a non-finite float or one with abs >= MAX_ABS_FLOAT is refused."""
    if isinstance(value, float):
        if not math.isfinite(value) or abs(value) >= MAX_ABS_FLOAT:
            raise ArtifactError()
        return 0.0 if value == 0.0 else value
    if isinstance(value, list):
        return [_canon(v) for v in value]
    if isinstance(value, dict):
        return {k: _canon(v) for k, v in value.items()}
    return value


def _checksum(envelope: dict) -> str:
    # canonical form on both sides: an envelope built here and one read back from JSONB hash the same text
    body = _canon({k: v for k, v in envelope.items() if k != "checksum"})
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _size(envelope: dict) -> int:
    return len(json.dumps(envelope, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def build_artifact(pipe, model_type: str, target_kind: str, features: Sequence[str], n_train: int,
                   spec_hash: str = "") -> dict:
    """Envelope for a fitted pipeline (imputer, scaler, model)."""
    if model_type not in KNOWN_TYPES or target_kind not in TARGET_KINDS:
        raise ArtifactError("artifact refused")
    imputer, scaler, model = (pipe.named_steps[k] for k in ("imputer", "scaler", "model"))
    if model_type == "lightgbm":
        booster = model.booster_
        payload = {"model_string": booster.model_to_string(), "num_trees": int(booster.num_trees())}
    else:
        coef = np.asarray(model.coef_, dtype=float).ravel()
        payload = {"coefficients": list(coef),
                   "intercept": float(np.asarray(model.intercept_, dtype=float).ravel()[0])}
    envelope = _canon(json_safe({
        "format_version": FORMAT_VERSION, "model_type": model_type, "target_kind": target_kind,
        "features": list(features), "n_train": int(n_train), "spec_hash": spec_hash,
        "preprocess": {"imputer_medians": list(imputer.statistics_), "scaler_mean": list(scaler.mean_),
                       "scaler_scale": list(scaler.scale_)},
        "payload": payload,
    }))
    envelope["checksum"] = _checksum(envelope)
    verify_artifact(envelope)
    return envelope


def _check_list(values: Any, n: int, allow_none: bool = False) -> None:
    if not isinstance(values, list) or len(values) != n:
        raise ArtifactError()
    for v in values:
        if v is None and allow_none:
            continue
        if (isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
                or abs(v) >= MAX_ABS_FLOAT):
            raise ArtifactError()


def verify_artifact(envelope: Any) -> dict:
    """Validate structure, bounds and checksum before anything is used. Returns the envelope."""
    try:
        if not isinstance(envelope, dict) or set(envelope) != _KEYS:
            raise ArtifactError()
        if _size(envelope) > MAX_ARTIFACT_BYTES:
            raise ArtifactError()
        version = envelope["format_version"]
        if isinstance(version, bool) or version != FORMAT_VERSION:
            raise ArtifactError()
        if envelope["model_type"] not in KNOWN_TYPES or envelope["target_kind"] not in TARGET_KINDS:
            raise ArtifactError()
        if envelope["checksum"] != _checksum(envelope):
            raise ArtifactError()
        feats = envelope["features"]
        if not isinstance(feats, list) or not feats or not all(isinstance(f, str) for f in feats):
            raise ArtifactError()
        n = len(feats)
        pre, payload = envelope["preprocess"], envelope["payload"]
        if not isinstance(pre, dict) or not isinstance(payload, dict):
            raise ArtifactError()
        _check_list(pre["imputer_medians"], n, allow_none=True)
        _check_list(pre["scaler_mean"], n)
        _check_list(pre["scaler_scale"], n)
        if envelope["model_type"] == "lightgbm":
            if (set(payload) != {"model_string", "num_trees"} or not isinstance(payload["model_string"], str)
                    or not isinstance(payload["num_trees"], int) or isinstance(payload["num_trees"], bool)):
                raise ArtifactError()
        else:
            _check_list(payload["coefficients"], n)
            b = payload["intercept"]
            if (isinstance(b, bool) or not isinstance(b, (int, float)) or not math.isfinite(b)
                    or abs(b) >= MAX_ABS_FLOAT):
                raise ArtifactError()
    except ArtifactError:
        raise
    except Exception:
        raise ArtifactError() from None
    return envelope


def predict_artifact(envelope: dict, X) -> np.ndarray:
    """Replay predictions from the stored numbers. X is a DataFrame or 2-D array in the stored feature order."""
    verify_artifact(envelope)
    pre, payload = envelope["preprocess"], envelope["payload"]
    n = len(envelope["features"])
    if hasattr(X, "columns"):
        if list(X.columns) != envelope["features"]:
            raise ArtifactError()
        arr = X.to_numpy(dtype=float)
    else:
        arr = np.asarray(X, dtype=float)
    if arr.ndim != 2 or arr.shape[1] != n:
        raise ArtifactError()
    med = np.array([0.0 if m is None else m for m in pre["imputer_medians"]], dtype=float)
    mean = np.array(pre["scaler_mean"], dtype=float)
    scale = np.array(pre["scaler_scale"], dtype=float)
    scale = np.where(scale == 0, 1.0, scale)
    arr = np.where(np.isnan(arr), med, arr)
    scaled = (arr - mean) / scale
    if envelope["model_type"] == "lightgbm":
        import lightgbm  # lazy; the checksum was verified above, before the native parser sees the text
        return lightgbm.Booster(model_str=payload["model_string"]).predict(scaled)
    z = scaled @ np.array(payload["coefficients"], dtype=float) + float(payload["intercept"])
    if envelope["target_kind"] == "binary":
        return 1.0 / (1.0 + np.exp(-z))
    return z


def verify_replay(envelope: dict, pipe, X, tol: float = 1e-9) -> bool:
    """True when the envelope reproduces the fitted pipeline's predictions on X within tol."""
    expected = pipe.predict_proba(X)[:, 1] if envelope["target_kind"] == "binary" else pipe.predict(X)
    return bool(np.max(np.abs(predict_artifact(envelope, X) - expected)) <= tol)
