"""Interpretable outputs for lab models (LAB-151-05).

Learner notes: features are standardized inside the pipeline, so a coefficient is the change in the
prediction (log-odds for a binary target) per 1 standard deviation of that feature, which makes the sizes
comparable across features.
"""
from __future__ import annotations

from src.lab.metrics import calibration_bins
from src.lab.serialize import verify_artifact

CALIBRATION_BINS = 10
GAIN_METHOD = "gain importance (total split gain), normalized to sum to 1"
LINEAR_METHOD = "signed coefficient on standardized features (per 1 standard deviation)"


def explain_model(envelope: dict) -> dict:
    """Signed standardized coefficients in feature order, plus the intercept (linear family)."""
    payload = envelope["payload"]
    if envelope["model_type"] == "lightgbm":
        return _explain_lightgbm(envelope)
    return {"method": LINEAR_METHOD, "intercept": float(payload["intercept"]),
            "items": [{"feature": f, "value": float(c)}
                      for f, c in zip(envelope["features"], payload["coefficients"])]}


def calibration_table(y, p) -> list[dict]:
    """10 equal-width bins; reuses metrics.calibration_bins (no second binning rule)."""
    return calibration_bins(y, p, n_bins=CALIBRATION_BINS)


def _explain_lightgbm(envelope: dict) -> dict:
    import lightgbm  # lazy
    verify_artifact(envelope)  # checksum first, then the native parser
    booster = lightgbm.Booster(model_str=envelope["payload"]["model_string"])
    gains = [float(g) for g in booster.feature_importance(importance_type="gain")]
    total = sum(gains)
    values = [g / total for g in gains] if total > 0 else [0.0] * len(gains)
    return {"method": GAIN_METHOD,
            "items": [{"feature": f, "value": v} for f, v in zip(envelope["features"], values)]}
