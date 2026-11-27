"""The publish gate, publish and retire (D-15, R-08, T-15-46, T-15-50, T-15-51).

Learner notes
-------------
* Publishing only controls VISIBILITY. Every frozen version gets live predictions from the day it is frozen, so a
  track record builds before anyone sees the model. The gate says when the record is long enough to show.
* The gate: a finished backtest of the exact recipe, at least `lab_publish_min_predictions` graded live
  predictions, and (when `lab_publish_require_ci`) a Brier-skill interval that is NOT entirely below zero. Fifty
  games is a weak sample (at 60 percent accuracy the 95 percent interval is about +/- 13.6 points), so the gate
  also returns the interval: it refuses a model that is demonstrably worse than the market, and shows the rest.
* The blended variant needs no backtest because none can exist: there are no historical opening lines (R-08).
* A publication row is the one row here that is updated: retiring sets retired_at and retired_by. It is not
  insert-only. Each publish or retire is one transaction that also records who did it and the gate evidence.
"""
from __future__ import annotations

import logging
import math
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select

from src.config.settings import settings
from src.lab import live
from src.lab.predict import json_safe
from src.lab.versions import check_actor
from src.models import LabRun, ModelPublication, ModelVersion

logger = logging.getLogger(__name__)

BLENDED_NOTE = ("The blended variant is live-only: no historical opening lines exist, so no backtest can exist "
                "(R-08). Its live record is the only evidence, which is why the live-prediction count applies.")


TARGET_REASON = "publication of this target is not available yet: only win-probability models can be published"
PROVISIONAL = "provisional"
LIVE = "live"
PROVISIONAL_LABEL = "Provisional, backtest record only"
BELOW_MARKET_REASON = "the backtest 95 percent Brier-skill interval against the market lies entirely below zero"
# Phase 17 (owner decision 2026-11-27): an owner may publish a version whose backtest trails the market, with
# that fact recorded in the gate evidence and disclosed in plain words on every public surface.
BELOW_MARKET_DISCLOSURE = "Picks winners well in testing, but its win percentages are less accurate than the betting market's."


def _num(value):
    """A finite float or None (stored metrics may hold NaN or None)."""
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _ci_pair(value):
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return [_num(value[0]), _num(value[1])]
    return [None, None]


def _backtest_evidence(run: LabRun) -> Optional[dict]:
    """Whitelisted numbers from a backtest run's metrics (never the raw metrics, fits or spec)."""
    m = run.metrics_json or {}
    if not m:
        return None
    model = (m.get("overall") or {}).get("model") or {}
    n_common = m.get("n_common")
    n_common = int(n_common) if isinstance(n_common, (int, float)) and math.isfinite(n_common) else 0
    n_pred = m.get("n_predictions")
    return {
        "first_season": m.get("first_test_season"), "last_season": m.get("last_test_season"),
        "n_predictions": int(n_pred) if isinstance(n_pred, (int, float)) and math.isfinite(n_pred) else None,
        "accuracy": _num(model.get("accuracy")), "accuracy_ci": _ci_pair(model.get("accuracy_ci")),
        "brier": _num(model.get("brier")), "skill_vs_market": _num(m.get("skill_vs_market")),
        "skill_ci": _ci_pair(m.get("skill_ci")), "n_common": n_common,
        # SRV-WR-03: "compared with the market" only when there were enough common games for the skill interval
        "market_compared": n_common >= live.MIN_N_FOR_INTERVAL,
    }


def _backtest_admissible(run: LabRun, accept_below_market: bool = False) -> tuple[bool, list[str], bool]:
    """Is this backtest strong enough to stand behind a provisional publication? (reasons when not)

    Returns (admissible, reasons, below_market_accepted). With `accept_below_market` the below-market interval
    is not a reason; the third value then records that the owner accepted it."""
    ev = _backtest_evidence(run)
    if ev is None:
        return False, ["the backtest has no stored metrics"], False
    reasons: list[str] = []
    accepted = False
    need = int(settings.lab_provisional_min_backtest_predictions)
    n = ev["n_predictions"] or 0
    if n < need:
        reasons.append(f"the backtest sample is {n} predictions; at least {need} are required")
    hi = ev["skill_ci"][1]
    if (settings.lab_publish_require_ci and ev["n_common"] >= live.MIN_N_FOR_INTERVAL
            and hi is not None and hi < 0.0):
        if accept_below_market:
            accepted = True
        else:
            reasons.append(BELOW_MARKET_REASON)
    return not reasons, reasons, accepted


class GateNotMet(Exception):
    """The publish gate is not satisfied; `gate` is the full evaluation (shown to the admin, no stack trace)."""

    def __init__(self, gate: dict):
        super().__init__("publish gate not met")
        self.gate = gate


class AlreadyPublished(Exception):
    """The version already has an active publication."""


class NotPublished(Exception):
    """The version has no active publication to retire."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _backtest_run(db, version: ModelVersion) -> Optional[LabRun]:
    """A finished backtest of THIS recipe: the run frozen with the version, else any done run with its spec hash."""
    if version.backtest_run_id is not None:
        run = db.get(LabRun, version.backtest_run_id)
        if run is not None and run.status == "done" and run.spec_hash == version.spec_hash:
            return run
    return db.execute(select(LabRun).where(
        LabRun.kind == "backtest", LabRun.model_key == version.model_key, LabRun.status == "done",
        LabRun.spec_hash == version.spec_hash).order_by(LabRun.id.desc()).limit(1)).scalars().first()


def active_publication(db, version_id: int) -> Optional[ModelPublication]:
    return db.execute(select(ModelPublication).where(
        ModelPublication.model_version_id == version_id, ModelPublication.retired_at.is_(None))
        .order_by(ModelPublication.id.desc()).limit(1)).scalars().first()


def evaluate_gate(db, version_id: int, now: Optional[datetime] = None, *, track: Optional[dict] = None,
                  accept_below_market: bool = False) -> dict:
    """The publish gate for one version. LookupError for an unknown id. `track` may be passed to avoid a recompute."""
    version = db.get(ModelVersion, int(version_id))
    if version is None:
        raise LookupError("no such model version")
    now = now or _utcnow()
    track = track if track is not None else live.track_record(db, version.id)
    blended = version.variant == "blended"
    min_predictions = int(settings.lab_publish_min_predictions)
    ci_required = bool(settings.lab_publish_require_ci)
    run = None if blended else _backtest_run(db, version)
    backtest_required = not blended
    backtest_ok = run is not None
    n_graded = int(track["n"])
    ci_lo, ci_hi = track["ci_lo"], track["ci_hi"]

    reasons: list[str] = []
    if backtest_required and not backtest_ok:
        reasons.append("no finished backtest of this exact recipe")
    unsupported_target = version.target != "home_win"
    if unsupported_target:
        reasons.append(TARGET_REASON)
    short_sample = n_graded < min_predictions
    if short_sample:
        reasons.append(f"{n_graded} graded live predictions; at least {min_predictions} are required")
    ci_ok = not (ci_required and ci_hi is not None and ci_hi < 0.0)
    if not ci_ok:
        reasons.append("the 95 percent Brier-skill interval against the market lies entirely below zero")

    # Provisional branch (15.1-CONTEXT): the same gate, with one relaxation. A short live record alone may be
    # waived when the exact recipe has an admissible backtest. Blended versions never qualify (no backtest exists).
    backtest = None if run is None else _backtest_evidence(run)
    backtest_reasons: list[str] = []
    backtest_admissible = False
    below_market_accepted = False
    if run is not None and not blended:
        backtest_admissible, backtest_reasons, below_market_accepted = _backtest_admissible(
            run, accept_below_market)
    provisional_allowed = bool(settings.lab_provisional_enabled) and not blended and backtest_admissible
    notes: list[str] = []
    mode: Optional[str] = None
    if not reasons:
        ok, mode = True, LIVE
    elif short_sample and len(reasons) == 1 and provisional_allowed:
        ok, mode = True, PROVISIONAL
        reasons = []
        notes.append(f"Provisional: {n_graded} of {min_predictions} graded live predictions. The public record "
                     f"shows the backtest only until the live record reaches {min_predictions}.")
        if below_market_accepted:
            notes.append("Owner accepted: the backtest trails the market; the public card discloses it.")
    else:
        ok = False
    return json_safe({
        "ok": ok, "reasons": reasons, "version_id": int(version.id), "variant": version.variant,
        "mode": mode, "provisional_allowed": provisional_allowed, "backtest": backtest,
        "backtest_reasons": backtest_reasons, "notes": notes,
        "below_market_accepted": bool(below_market_accepted and mode == PROVISIONAL),
        "min_predictions": min_predictions, "n_graded": n_graded,
        "backtest_required": backtest_required, "backtest_ok": backtest_ok,
        "backtest_run_id": None if run is None else int(run.id),
        "ci_required": ci_required, "ci_lo": ci_lo, "ci_hi": ci_hi, "ci_ok": ci_ok,
        "brier_skill": track["brier_skill"], "n_with_market": track["n_with_market"],
        "blended_note": BLENDED_NOTE if blended else None,
        "evaluated_at": now.isoformat(),
    })


def publish(db, version_id: int, *, actor: str, accept_below_market: bool = False) -> ModelPublication:
    """Publish a frozen version if the gate passes, in one transaction with its evidence.

    Raises LookupError (no such version), AlreadyPublished, GateNotMet (carries the gate). The version row is
    locked (SELECT ... FOR UPDATE; a lock is not an UPDATE, so the insert-only trigger stays out of it) so two
    admins cannot both pass the already-published check.
    """
    actor = check_actor(actor)
    version = db.execute(select(ModelVersion).where(ModelVersion.id == int(version_id)).with_for_update()
                         ).scalars().first()
    if version is None:
        db.rollback()
        raise LookupError("no such model version")
    if active_publication(db, version.id) is not None:
        db.rollback()
        raise AlreadyPublished("this version is already published")
    gate = evaluate_gate(db, version.id, accept_below_market=accept_below_market)
    if not gate["ok"]:
        db.rollback()
        raise GateNotMet(gate)
    row = ModelPublication(model_version_id=version.id, published_by=actor, published_at=_utcnow(),
                           gate_json=gate, mode=gate["mode"])
    db.add(row)
    db.commit()
    logger.info("model version %s published by %s (n_graded=%s)", version.id, actor, gate["n_graded"])
    return row


RETIRE_REASONS = ("manual", "interval_rule")
INTERVAL_ACTOR = "system:interval_rule"


def below_market_accepted(publication: ModelPublication) -> bool:
    """The owner published this version knowing its backtest trails the market (disclosed publicly)."""
    return bool((publication.gate_json or {}).get("below_market_accepted"))


def interval_failed(track: dict) -> bool:
    """True when the live 95 percent Brier-skill interval lies entirely below zero (and the interval is required)."""
    hi = track.get("ci_hi")
    return bool(settings.lab_publish_require_ci and hi is not None and hi < 0.0)


def record_mode(publication: ModelPublication, track: dict) -> str:
    """The mode the public page shows now: provisional until the live record reaches the minimum, then live."""
    if publication.mode == PROVISIONAL and int(track["n"]) < int(settings.lab_publish_min_predictions):
        return PROVISIONAL
    return LIVE


def enforce_interval_rule(db, now: Optional[datetime] = None) -> dict:
    """Retire every active provisional publication whose live interval is entirely below zero.

    Only provisional publications are retired automatically; live-mode publications keep the Phase 15 behaviour.
    Reads first (short sessions), then one transaction per retirement. Idempotent: a retired row is not seen again.
    """
    now = now or _utcnow()
    rows = db.execute(select(ModelPublication.id, ModelPublication.model_version_id,
                             ModelPublication.gate_json).where(
        ModelPublication.retired_at.is_(None), ModelPublication.mode == PROVISIONAL)).all()
    db.rollback()
    # A publication the owner accepted as trailing the market is exempt: that weakness is already disclosed.
    failing = [(pid, vid) for pid, vid, gj in rows
               if not (gj or {}).get("below_market_accepted") and interval_failed(live.track_record(db, vid))]
    db.rollback()
    retired = 0
    for pid, vid in failing:
        row = db.execute(select(ModelPublication).where(
            ModelPublication.id == pid, ModelPublication.retired_at.is_(None)).with_for_update()).scalars().first()
        if row is None:
            db.rollback()
            continue
        row.retired_at = now
        row.retired_by = INTERVAL_ACTOR
        row.retire_reason = "interval_rule"
        db.commit()
        retired += 1
        logger.warning("provisional publication %s of version %s retired: interval entirely below zero", pid, vid)
    return {"checked": len(rows), "retired": retired}


def retire(db, version_id: int, *, actor: str, reason: str = "manual") -> ModelPublication:
    """Retire the active publication of a version: sets retired_at and retired_by together, one transaction."""
    actor = check_actor(actor)
    if reason not in RETIRE_REASONS:
        raise ValueError("unknown retire reason")
    if db.get(ModelVersion, int(version_id)) is None:
        db.rollback()
        raise LookupError("no such model version")
    row = db.execute(select(ModelPublication).where(
        ModelPublication.model_version_id == int(version_id), ModelPublication.retired_at.is_(None))
        .order_by(ModelPublication.id.desc()).limit(1).with_for_update()).scalars().first()
    if row is None:
        db.rollback()
        raise NotPublished("this version has no active publication")
    row.retired_at = _utcnow()
    row.retired_by = actor
    row.retire_reason = reason
    db.commit()
    logger.info("model version %s retired by %s", version_id, actor)
    return row
