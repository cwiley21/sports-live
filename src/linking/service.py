"""Stateful D-01..D-03 linking service.

link_record applies matcher outcomes: auto links only for crosswalk_id / exact_profile, everything
else is stored as 'quarantined' with up to three candidates. Locked rows (confirmed, rejected,
created) are never modified by an import: a contradicting import is recorded as a reviewable
`conflict` plus a 'conflict_logged' event. Functions flush but NEVER commit; the caller (job
runner unit transaction or admin route) owns the commit. Writes only provider_id_links,
provider_link_events and canonical_entities.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime
from typing import Optional

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.ingest.parse_util import fold_name
from src.linking.keys import canon_key
from src.linking.matcher import MATCHERS, generate_player_candidates
from src.linking.records import MatchOutcome, ProviderRecord
from src.models import CanonicalEntity, ProviderIdLink, ProviderLinkEvent

LOCKED_STATUSES = ("confirmed", "rejected", "created")


class LinkError(Exception):
    pass


class LinkNotFound(LinkError):
    pass


class AlreadyDecided(LinkError):
    pass


class CreateNotAllowed(LinkError):
    pass


class NotACandidate(LinkError):
    pass


class TargetOccupied(LinkError):
    pass


@dataclass(frozen=True)
class LinkResult:
    link: ProviderIdLink
    outcome: str  # auto | quarantined | unchanged | conflict | invalidated
    created: bool
    conflict_logged: bool


# ------------------------------------------------------------------ helpers

def _utcnow() -> datetime:
    return datetime.utcnow()


def _iso(value) -> Optional[str]:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return None if value is None else str(value)


def _snapshot(rec: ProviderRecord) -> dict:
    snap = {
        "name": rec.name, "team_abbr": rec.team_abbr, "team_key": rec.team_key,
        "position": rec.position, "birth_date": _iso(rec.birth_date),
        "crosswalk": {str(k): str(v) for k, v in sorted((rec.crosswalk or {}).items())},
        "as_of_date": _iso(rec.as_of_date),
    }
    # When an adapter matched on an adjusted position, keep what the provider actually reported
    # for the audit trail. Like as_of_date it is context, not identity: _normalize leaves it out.
    reported = (rec.extra or {}).get("provider_position")
    if reported is not None:
        snap["provider_position"] = str(reported)
    return snap


def _lower(value) -> Optional[str]:
    if value is None:
        return None
    text_value = str(value).strip().lower()
    return text_value or None


def _normalize(snap: dict) -> dict:
    """Canonical identity evidence: folded name, lowered strings, ISO dates, sorted crosswalk.

    as_of_date is context, not identity: it stays in the stored snapshot for display but is left
    out here, so a newer import date alone never re-flags a locked link as a conflict (MD-04).
    """
    name = snap.get("name")
    return {
        "name": fold_name(name) if name else None,
        "team_abbr": _lower(snap.get("team_abbr")), "team_key": _lower(snap.get("team_key")),
        "position": _lower(snap.get("position")), "birth_date": _iso(snap.get("birth_date")),
        "crosswalk": {str(k): str(v) for k, v in sorted((snap.get("crosswalk") or {}).items())},
    }


def _dumps(value) -> str:
    return json.dumps(value, sort_keys=True, default=str)


def _candidates(outcome: MatchOutcome) -> list:
    return [{"internal_key": c.internal_key, "name": c.name, "team": c.team, "position": c.position,
             "birth_date": _iso(c.birth_date), "ids": list(c.ids), "matched_on": list(c.matched_on)}
            for c in outcome.candidates]


def _event(db: Session, link: ProviderIdLink, name: str, detail: dict, actor: Optional[int] = None,
           now: Optional[datetime] = None) -> ProviderLinkEvent:
    row = ProviderLinkEvent(link_id=link.id, event=name, detail_json=_dumps(detail),
                            actor_user_id=actor, created_at=now or _utcnow())
    db.add(row)
    db.flush()
    return row


def _event_once(db: Session, link: ProviderIdLink, name: str, detail: dict, now=None) -> None:
    dup = db.execute(select(ProviderLinkEvent.id).where(
        ProviderLinkEvent.link_id == link.id, ProviderLinkEvent.event == name,
        ProviderLinkEvent.detail_json == _dumps(detail)).limit(1)).first()
    if dup is None:
        _event(db, link, name, detail, None, now)


def _find(db: Session, rec: ProviderRecord) -> Optional[ProviderIdLink]:
    return db.execute(
        select(ProviderIdLink).where(
            ProviderIdLink.provider == rec.provider, ProviderIdLink.sport == rec.sport,
            ProviderIdLink.entity_type == rec.entity_type,
            ProviderIdLink.provider_key == str(rec.provider_key),
        ).execution_options(populate_existing=True)
    ).scalar_one_or_none()


def _fingerprint(incoming_key, incoming_rule, snapshot: dict) -> str:
    payload = _dumps({"incoming_internal_key": incoming_key, "incoming_rule": incoming_rule,
                      "snapshot": snapshot})
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _fallback_candidates(db: Session, rec: ProviderRecord) -> list:
    if rec.entity_type != "player":
        return []
    return _candidates(MatchOutcome(kind="quarantine", candidates=generate_player_candidates(db, rec)))


# ------------------------------------------------------------------ link_record

def link_record(db: Session, record: ProviderRecord, *, now: Optional[datetime] = None) -> LinkResult:
    now = now or _utcnow()
    if record.entity_type not in MATCHERS:
        raise ValueError(f"unsupported entity_type {record.entity_type!r}")
    return _link(db, record, now, retry=True)


def _link(db: Session, rec: ProviderRecord, now: datetime, retry: bool) -> LinkResult:
    existing = _find(db, rec)
    snap = _snapshot(rec)
    if existing is not None and existing.locked:
        return _locked_path(db, existing, rec, snap, now)
    outcome = MATCHERS[rec.entity_type](db, rec)
    if existing is None:
        return _insert(db, rec, snap, outcome, now, retry)
    return _unlocked_path(db, existing, rec, snap, outcome, now)


def _locked_path(db, link, rec, snap, now) -> LinkResult:
    stored = json.loads(link.provider_snapshot_json) if link.provider_snapshot_json else None
    if stored is None:
        return LinkResult(link, "unchanged", False, False)
    old, new = _normalize(stored), _normalize(snap)
    if old == new:
        return LinkResult(link, "unchanged", False, False)
    outcome = MATCHERS[rec.entity_type](db, rec)
    key = outcome.internal_key if outcome.kind == "auto" else None
    rule = outcome.rule if outcome.kind == "auto" else "none"
    fingerprint = _fingerprint(key, rule, new)
    if link.conflict:
        if json.loads(link.conflict).get("fingerprint") == fingerprint:
            return LinkResult(link, "conflict", False, False)
    conflict = {
        "manual_internal_key": link.internal_key, "manual_status": link.status,
        "incoming_internal_key": key, "incoming_rule": rule,
        "changed_fields": sorted(k for k in new if old.get(k) != new[k]),
        "detected_at": now.isoformat(), "fingerprint": fingerprint,
    }
    link.conflict = _dumps(conflict)
    link.conflict_reviewed_at = None
    link.conflict_reviewed_by = None
    db.flush()
    _event(db, link, "conflict_logged", {"conflict": conflict, "incoming_snapshot": snap}, None, now)
    return LinkResult(link, "conflict", False, True)


def _new_link(rec, snap, outcome: MatchOutcome, now, *, force_quarantine=False) -> ProviderIdLink:
    auto = outcome.kind == "auto" and not force_quarantine
    return ProviderIdLink(
        provider=rec.provider, sport=rec.sport, entity_type=rec.entity_type,
        provider_key=str(rec.provider_key),
        internal_key=outcome.internal_key if auto else None,
        status="auto" if auto else "quarantined",
        match_rule=outcome.rule if auto else "none",
        locked=False, candidates_json=None if auto else _dumps(_candidates(outcome)),
        provider_snapshot_json=_dumps(snap), created_at=now, updated_at=now)


def _try_insert(db, link) -> bool:
    try:
        with db.begin_nested():
            db.add(link)
            db.flush()
    except IntegrityError:
        return False
    return True


def _insert(db, rec, snap, outcome, now, retry) -> LinkResult:
    link = _new_link(rec, snap, outcome, now)
    if _try_insert(db, link):
        if link.status == "auto":
            _event(db, link, "auto_linked", {"rule": outcome.rule, "internal_key": link.internal_key}, None, now)
            return LinkResult(link, "auto", True, False)
        _event(db, link, "quarantined", {"reason": outcome.reason}, None, now)
        return LinkResult(link, "quarantined", True, False)
    winner = _find(db, rec)
    if winner is not None:  # uq_provider_link_key lost: run the existing-row path once
        if not retry:
            raise IntegrityError("provider link insert", {}, Exception("repeated link-key conflict"))
        return _link(db, rec, now, retry=False)
    # a partial target index (uq_provider_player_target or uq_provider_game_team_target) lost the race: keep the winner, store this key quarantined
    losing = _new_link(rec, snap, outcome, now, force_quarantine=True)
    if not _try_insert(db, losing):
        raise IntegrityError("provider link insert", {}, Exception("unexpected integrity failure"))
    losing.candidates_json = _dumps(_candidates(outcome) or _fallback_candidates(db, rec))
    db.flush()
    _event(db, losing, "quarantined", {"reason": "internal_already_linked",
                                       "internal_key": outcome.internal_key}, None, now)
    return LinkResult(losing, "quarantined", True, False)


def _unlocked_path(db, link, rec, snap, outcome, now) -> LinkResult:
    snap_json = _dumps(snap)
    if link.status == "auto":
        if outcome.kind == "auto" and outcome.internal_key == link.internal_key:
            if link.provider_snapshot_json != snap_json:
                link.provider_snapshot_json = snap_json
                link.updated_at = now
                db.flush()
            return LinkResult(link, "unchanged", False, False)
        old_key = link.internal_key
        cands = _candidates(outcome) or _fallback_candidates(db, rec)
        link.status, link.internal_key, link.match_rule = "quarantined", None, "none"
        link.candidates_json, link.provider_snapshot_json, link.updated_at = _dumps(cands), snap_json, now
        db.flush()
        _event(db, link, "auto_link_invalidated",
               {"previous_internal_key": old_key, "new_internal_key": outcome.internal_key,
                "reason": outcome.reason}, None, now)
        return LinkResult(link, "invalidated", False, False)
    # quarantined
    if outcome.kind == "auto":
        try:
            with db.begin_nested():
                link.status, link.internal_key, link.match_rule = "auto", outcome.internal_key, outcome.rule
                link.candidates_json, link.provider_snapshot_json, link.updated_at = None, snap_json, now
                db.flush()
        except IntegrityError:
            db.refresh(link)
            _event_once(db, link, "quarantined", {"reason": "internal_already_linked",
                                                  "internal_key": outcome.internal_key}, now)
            return LinkResult(link, "unchanged", False, False)
        _event(db, link, "auto_linked", {"rule": outcome.rule, "internal_key": link.internal_key}, None, now)
        return LinkResult(link, "auto", False, False)
    cands_json = _dumps(_candidates(outcome))
    if link.candidates_json != cands_json or link.provider_snapshot_json != snap_json:
        link.candidates_json, link.provider_snapshot_json, link.updated_at = cands_json, snap_json, now
        db.flush()
    return LinkResult(link, "unchanged", False, False)


# ------------------------------------------------------------------ manual decisions

def _load(db: Session, link_id: int) -> ProviderIdLink:
    link = db.execute(select(ProviderIdLink).where(ProviderIdLink.id == link_id)
                      .execution_options(populate_existing=True)).scalar_one_or_none()
    if link is None:
        raise LinkNotFound(f"link {link_id} not found")
    return link


def _decision_values(status: str, internal_key: Optional[str], actor: Optional[int], now: datetime) -> dict:
    return {"status": status, "internal_key": internal_key, "match_rule": "manual", "locked": True,
            "decided_by": actor, "decided_at": now, "updated_at": now}


def _claim(db: Session, link_id: int, values: dict) -> bool:
    """Conditional UPDATE ... WHERE id AND status='quarantined'; True when this call won."""
    result = db.execute(update(ProviderIdLink)
                        .where(ProviderIdLink.id == link_id, ProviderIdLink.status == "quarantined")
                        .values(**values).execution_options(synchronize_session=False))
    return result.rowcount == 1


def _lost(db: Session, link_id: int) -> LinkError:
    _load(db, link_id)  # LinkNotFound when missing
    return AlreadyDecided(f"link {link_id} was already decided")


def confirm_link(db: Session, link_id: int, candidate_internal_key: str, *, actor_user_id: Optional[int],
                 now: Optional[datetime] = None) -> ProviderIdLink:
    now = now or _utcnow()
    link = _load(db, link_id)
    if link.status != "quarantined":
        raise AlreadyDecided(f"link {link_id} is {link.status}")
    stored = json.loads(link.candidates_json) if link.candidates_json else []
    if candidate_internal_key not in {c.get("internal_key") for c in stored}:
        raise NotACandidate(candidate_internal_key)
    won = False
    try:
        with db.begin_nested():
            won = _claim(db, link_id, _decision_values("confirmed", candidate_internal_key, actor_user_id, now))
            db.flush()
    except IntegrityError:
        link = _load(db, link_id)
        _event_once(db, link, "target_occupied", {"internal_key": candidate_internal_key}, now)
        raise TargetOccupied(candidate_internal_key) from None
    if not won:
        raise _lost(db, link_id)
    link = _load(db, link_id)
    _event(db, link, "confirmed", {"internal_key": candidate_internal_key}, actor_user_id, now)
    return link


def reject_link(db: Session, link_id: int, *, actor_user_id: Optional[int],
                now: Optional[datetime] = None) -> ProviderIdLink:
    now = now or _utcnow()
    _load(db, link_id)
    if not _claim(db, link_id, _decision_values("rejected", None, actor_user_id, now)):
        raise _lost(db, link_id)
    link = _load(db, link_id)
    _event(db, link, "rejected", {}, actor_user_id, now)
    return link


class _Lost(Exception):
    pass


def create_new_link(db: Session, link_id: int, *, actor_user_id: Optional[int],
                    now: Optional[datetime] = None) -> ProviderIdLink:
    now = now or _utcnow()
    link = _load(db, link_id)
    if link.status != "quarantined":
        raise AlreadyDecided(f"link {link_id} is {link.status}")
    if link.entity_type not in ("player", "team"):
        raise CreateNotAllowed(f"create-new is not allowed for {link.entity_type}")
    snap = json.loads(link.provider_snapshot_json) if link.provider_snapshot_json else {}
    try:
        with db.begin_nested():
            entity = CanonicalEntity(entity_type=link.entity_type, sport=link.sport,
                                     display_name=snap.get("name") or link.provider_key,
                                     created_by_link_id=link.id, created_at=now)
            db.add(entity)
            db.flush()
            if not _claim(db, link_id, _decision_values("created", canon_key(entity.id), actor_user_id, now)):
                raise _Lost()
            db.flush()
    except _Lost:
        raise _lost(db, link_id) from None
    link = _load(db, link_id)
    _event(db, link, "created", {"internal_key": link.internal_key}, actor_user_id, now)
    return link


def review_conflict(db: Session, link_id: int, *, actor_user_id: Optional[int],
                    now: Optional[datetime] = None) -> ProviderIdLink:
    """Clear the review flag only: sets conflict_reviewed_at / conflict_reviewed_by."""
    now = now or _utcnow()
    _load(db, link_id)
    result = db.execute(update(ProviderIdLink)
                        .where(ProviderIdLink.id == link_id, ProviderIdLink.conflict.is_not(None),
                               ProviderIdLink.conflict_reviewed_at.is_(None))
                        .values(conflict_reviewed_at=now, conflict_reviewed_by=actor_user_id)
                        .execution_options(synchronize_session=False))
    if result.rowcount != 1:
        raise AlreadyDecided(f"link {link_id} has no unreviewed conflict")
    link = _load(db, link_id)
    _event(db, link, "conflict_reviewed", {}, actor_user_id, now)
    return link
