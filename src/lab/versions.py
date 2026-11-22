"""Frozen model versions (R-12, D-15).

Learner notes
-------------
* What "frozen" means here. The default models are re-fit every week (walk-forward), so there is no single
  fitted object to freeze. A version freezes the RECIPE: the model key, its features, hyperparameters, the
  training-window policy and a hash of the whole definition. Every live prediction then stores the exact fitted
  numbers it used in `fit_json` (plain JSON, never a pickle), so auditing one prediction needs only its row.
* `model_versions` is insert-only (a database trigger refuses UPDATE and DELETE), so who froze a version
  (`created_by`) has to be written at insert: it can never be added afterwards.
"""
from __future__ import annotations

import logging
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from src.lab import serialize
from src.lab.defaults import ModelDef, get_model
from src.lab.spec import SpecError, validate_spec
from src.models import LabRun, ModelVersion

logger = logging.getLogger(__name__)

ACTOR_MAX = 60
DISPLAY_NAMES = {
    "nfl_gw_matchup_perf": "Matchup ratings",
    "nfl_gw_logit_perf": "Logistic win model",
    "nfl_gw_logit_wx_perf": "Logistic win model (weather inputs from live capture only)",
    "nfl_gw_blended": "Blended with opening line",
    "nba_gw_logit_perf": "NBA logistic win model",
}
TRAINING_POLICY = ("walk-forward: each week trains only on completed regular-season games that kicked off "
                   "strictly before that week's first kickoff")


class FreezeConflict(Exception):
    """Two freezes of the same model raced for the same version number; retry."""


def display_name(model_key: str, spec_json: Optional[dict] = None) -> str:
    """Public name of a version: a fixed name for a default model, derived from the spec for a builder model."""
    if model_key in DISPLAY_NAMES:
        return DISPLAY_NAMES[model_key]
    if model_key.startswith("lab_") and isinstance(spec_json, dict):
        model_type, sport = spec_json.get("model_type"), spec_json.get("sport")
        if isinstance(model_type, str) and isinstance(sport, str):
            return f"Analyst {model_type} model ({sport.upper()})"
    return model_key


def check_actor(actor: str) -> str:
    """The authenticated admin's identifier as stored in created_by, published_by and retired_by."""
    if not isinstance(actor, str) or not actor.strip():
        raise ValueError("an actor is required")
    actor = actor.strip()
    if len(actor) > ACTOR_MAX:
        raise ValueError(f"actor is longer than {ACTOR_MAX} characters")
    return actor


def _training_window(model: ModelDef) -> dict:
    return {"policy": TRAINING_POLICY, "first_train_season": model.first_train_season,
            "first_test_season": model.first_test_season}


def freeze_version(db, model_key: str, *, actor: str) -> ModelVersion:
    """Freeze the current recipe of a registry model as the next version of that key and commit.

    Raises ValueError for a key that is not in the registry (the message never echoes it). The newest finished
    backtest of the exact recipe is recorded as evidence; the live-only blended model has none by design (R-08).
    """
    model = get_model(model_key)
    actor = check_actor(actor)
    run_id: Optional[int] = None
    if not model.live_only:
        run_id = db.execute(select(LabRun.id).where(
            LabRun.kind == "backtest", LabRun.model_key == model.key, LabRun.status == "done",
            LabRun.spec_hash == model.spec_hash)
            .order_by(LabRun.id.desc()).limit(1)).scalar()
    version = int(db.execute(select(func.max(ModelVersion.version)).where(
        ModelVersion.model_key == model.key)).scalar() or 0) + 1
    row = ModelVersion(
        model_key=model.key, variant=model.variant, sport=model.sport, target=model.target, version=version,
        spec_json=model.to_json(), spec_hash=model.spec_hash, recipe_json=dict(model.recipe),
        training_window_json=_training_window(model), backtest_run_id=run_id, created_by=actor)
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise FreezeConflict("another freeze of this model won the version number") from None
    logger.info("model %s frozen as version %s by %s", model.key, version, actor)
    return row


# ---------------------------------------------------------------------------
# freezing an analyst run (plan 15.1-21, R-12, A-10)
# ---------------------------------------------------------------------------

BUILDER_TRAINING_POLICY = ("fixed artifact: the final fit of the frozen run, never silently refit; "
                           "to refit, run the experiment again and freeze a new version")


class FreezeError(Exception):
    """A refused freeze of a run. `code` is fixed and safe to return; the message never echoes run content."""

    code = "freeze_refused"

    def __init__(self):
        super().__init__(self.code)


class RunNotFound(FreezeError):
    code = "run_not_found"


class RunNotDone(FreezeError):
    code = "run_not_done"


class SpecInvalid(FreezeError):
    code = "spec_invalid"


class ArtifactMissing(FreezeError):
    code = "artifact_missing"


class ArtifactInvalid(FreezeError):
    code = "artifact_invalid"


class AlreadyFrozen(FreezeError):
    code = "already_frozen"


def freeze_run(db, run_id: int, *, actor: str) -> ModelVersion:
    """Freeze one exact, successful analyst run as the next version of its builder model key and commit once.

    The version stores the run's spec, spec hash, the run id as backtest_run_id and the run's checked artifact
    envelope. Raises a FreezeError subclass (fixed code) or FreezeConflict (version-number race).
    """
    actor = check_actor(actor)
    run = db.execute(select(LabRun).where(LabRun.id == int(run_id)).with_for_update()).scalars().first()
    if run is None:
        db.rollback()
        raise RunNotFound()
    try:
        if run.kind != "backtest" or run.status != "done":
            raise RunNotDone()
        try:
            spec = validate_spec(run.spec_json)
        except SpecError:
            raise SpecInvalid() from None
        if run.spec_hash != spec.spec_hash:
            raise SpecInvalid()
        envelope = (run.metrics_json or {}).get("artifact")
        if not isinstance(envelope, dict) or not envelope:
            raise ArtifactMissing()
        try:
            serialize.verify_artifact(envelope)
        except serialize.ArtifactError:
            raise ArtifactInvalid() from None
        if envelope.get("spec_hash") != spec.spec_hash:
            raise ArtifactInvalid()
        if db.execute(select(ModelVersion.id).where(ModelVersion.backtest_run_id == run.id).limit(1)).first():
            raise AlreadyFrozen()
        version = int(db.execute(select(func.max(ModelVersion.version)).where(
            ModelVersion.model_key == spec.model_key)).scalar() or 0) + 1
        model = spec.to_model_def()
        finished = run.finished_at
        row = ModelVersion(
            model_key=spec.model_key, variant=spec.variant, sport=spec.sport, target=spec.target, version=version,
            spec_json=spec.canonical_dict(), spec_hash=spec.spec_hash, recipe_json=dict(model.recipe),
            training_window_json={"policy": BUILDER_TRAINING_POLICY, "n_train": int(envelope["n_train"]),
                                  "trained_through": None if finished is None else finished.isoformat()},
            artifact_json=envelope, backtest_run_id=int(run.id), created_by=actor)
        db.add(row)
        db.commit()
    except FreezeError:
        db.rollback()
        raise
    except IntegrityError:
        db.rollback()
        raise FreezeConflict("another freeze of this model won the version number") from None
    logger.info("run %s frozen as %s version %s by %s", run.id, spec.model_key, version, actor)
    return row
