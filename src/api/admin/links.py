"""ID review endpoints (D-02/D-03): stored data only, no provider calls."""
import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from src.core.database import get_db
from src.core.identity import resolve_request_user
from src.linking import service
from src.linking.keys import DECIDED_STATUSES, parse_internal_key
from src.models import CanonicalEntity, Player, ProviderIdLink, User
from src.providers import registry as provider_registry

router = APIRouter()
PAGE_SIZE = 50
CREATABLE = ("player", "team")


class ConfirmBody(BaseModel):
    candidate_internal_key: str = Field(max_length=80)


def _canonical(provider: str) -> str:
    try:
        return provider_registry.canonical_key(provider)
    except KeyError:
        return provider


def _label(provider: str) -> str:
    try:
        return provider_registry.get_provider(provider).label
    except KeyError:
        return provider


def _load_json(text_value, default):
    if not text_value:
        return default
    try:
        return json.loads(text_value)
    except ValueError:
        return default


def _unreviewed():
    return and_(ProviderIdLink.conflict.is_not(None), ProviderIdLink.conflict_reviewed_at.is_(None))


def _team_labels(db: Session, links) -> dict[tuple, str]:
    """Readable team for records that carry only a provider team key (e.g. a Sportradar uuid).

    Resolves (provider, sport, team_key) through that provider's decided team link to the ESPN
    abbreviation, falling back to the abbreviation on the team link's own snapshot. Display only;
    stored snapshots and matching are untouched.
    """
    wanted = set()
    for link in links:
        snap = _load_json(link.provider_snapshot_json, {})
        if not snap.get("team_abbr") and snap.get("team_key"):
            wanted.add((link.provider, link.sport, str(snap["team_key"])))
    out: dict[tuple, str] = {}
    for provider, sport, team_key in wanted:
        team_link = db.execute(select(ProviderIdLink).where(
            ProviderIdLink.provider == provider, ProviderIdLink.sport == sport,
            ProviderIdLink.entity_type == "team", ProviderIdLink.provider_key == team_key,
            ProviderIdLink.status.in_(DECIDED_STATUSES),
            ProviderIdLink.internal_key.is_not(None))).scalars().first()
        if team_link is None:
            continue
        abbr = None
        try:
            kind, ident = parse_internal_key(team_link.internal_key)
        except ValueError:
            kind, ident = None, None
        if kind == "espn":
            abbr = db.scalar(select(Player.current_team_abbr).where(
                Player.sport == sport, Player.current_team_id == ident,
                Player.current_team_abbr.is_not(None)).limit(1))
        abbr = abbr or _load_json(team_link.provider_snapshot_json, {}).get("team_abbr")
        if abbr:
            out[(provider, sport, team_key)] = abbr
    return out


def _team(link: ProviderIdLink, snap: dict, labels: dict) -> Optional[str]:
    if snap.get("team_abbr"):
        return snap["team_abbr"]
    key = snap.get("team_key")
    if not key:
        return None
    return labels.get((link.provider, link.sport, str(key)), key)


def _reported_position(snap: dict):
    """The position the provider reported (an adapter may have matched on an adjusted one)."""
    return snap.get("provider_position") or snap.get("position")


def _item(link: ProviderIdLink, labels: Optional[dict] = None) -> dict:
    snap = _load_json(link.provider_snapshot_json, {})
    return {
        "id": link.id, "entity_type": link.entity_type, "provider": link.provider,
        "provider_label": _label(link.provider), "provider_key": link.provider_key,
        "sport": link.sport, "name": snap.get("name"),
        "team": _team(link, snap, labels or {}), "position": _reported_position(snap),
        "birth_date": snap.get("birth_date"), "status": link.status,
        "candidate_count": len(_load_json(link.candidates_json, [])),
        "has_unreviewed_conflict": bool(link.conflict) and link.conflict_reviewed_at is None,
    }


@router.get("/links")
def list_links(provider: Optional[str] = Query(None), sport: Optional[str] = Query(None),
               entity_type: Optional[str] = Query(None), conflicts_only: bool = Query(False),
               page: int = Query(1, ge=1), db: Session = Depends(get_db)):
    where = [_unreviewed()] if conflicts_only else [
        or_(ProviderIdLink.status == "quarantined", _unreviewed())]
    if provider:
        where.append(ProviderIdLink.provider == _canonical(provider))
    if sport:
        where.append(ProviderIdLink.sport == sport)
    if entity_type:
        where.append(ProviderIdLink.entity_type == entity_type)
    total = db.scalar(select(func.count()).select_from(ProviderIdLink).where(*where)) or 0
    rows = db.execute(select(ProviderIdLink).where(*where)
                      .order_by(ProviderIdLink.created_at, ProviderIdLink.id)
                      .limit(PAGE_SIZE).offset((page - 1) * PAGE_SIZE)).scalars().all()
    labels = _team_labels(db, rows)
    return {"total": total, "page": page, "page_size": PAGE_SIZE,
            "items": [_item(r, labels) for r in rows]}


def _internal_name(db: Session, link: ProviderIdLink, key: Optional[str]) -> Optional[str]:
    try:
        kind, ident = parse_internal_key(key)
    except ValueError:
        return None
    if kind == "espn":
        return db.scalar(select(Player.name).where(Player.espn_id == ident, Player.sport == link.sport))
    if ident.isdigit():
        return db.scalar(select(CanonicalEntity.display_name).where(CanonicalEntity.id == int(ident)))
    return None


def _candidate(c: dict) -> dict:
    try:
        internal_id = parse_internal_key(c.get("internal_key"))[1]
    except ValueError:
        internal_id = None
    return {"internal_id": internal_id, "internal_key": c.get("internal_key"), "name": c.get("name"),
            "team": c.get("team"), "position": c.get("position"), "birth_date": c.get("birth_date"),
            "ids": c.get("ids") or [], "matched_on": c.get("matched_on") or []}


def _conflict(db: Session, link: ProviderIdLink) -> Optional[dict]:
    raw = _load_json(link.conflict, None)
    if not isinstance(raw, dict):
        return None
    key = raw.get("manual_internal_key") or link.internal_key
    try:
        manual_id = parse_internal_key(key)[1]
    except ValueError:
        manual_id = None
    decided_by = db.get(User, link.decided_by) if link.decided_by is not None else None
    return {"manual_internal_id": manual_id, "manual_internal_name": _internal_name(db, link, key),
            "manual_status": raw.get("manual_status") or link.status,
            "decided_by": decided_by.username if decided_by is not None else None,
            "decided_at": link.decided_at, "changed_fields": raw.get("changed_fields") or [],
            "reviewed": link.conflict_reviewed_at is not None}


@router.get("/links/{link_id}")
def get_link(link_id: int, db: Session = Depends(get_db)):
    link = db.get(ProviderIdLink, link_id)
    if link is None:
        raise HTTPException(status_code=404, detail="not_found")
    snap = _load_json(link.provider_snapshot_json, {})
    ids = [{"label": "Provider ID", "value": link.provider_key}]
    ids += [{"label": str(k).upper() + " ID", "value": str(v)}
            for k, v in sorted((snap.get("crosswalk") or {}).items())]
    return {
        "id": link.id, "entity_type": link.entity_type, "provider": link.provider,
        "provider_label": _label(link.provider), "provider_key": link.provider_key,
        "sport": link.sport, "status": link.status,
        "can_create_new": link.status == "quarantined" and link.entity_type in CREATABLE,
        "provider_record": {"name": snap.get("name"),
                            "team": _team(link, snap, _team_labels(db, [link])),
                            "position": _reported_position(snap), "birth_date": snap.get("birth_date"),
                            "ids": ids},
        "candidates": [_candidate(c) for c in _load_json(link.candidates_json, [])[:3]],
        "conflict": _conflict(db, link),
    }


_REFUSALS = ((service.LinkNotFound, 404, "not_found"), (service.AlreadyDecided, 409, "already_decided"),
             (service.NotACandidate, 422, "not_a_candidate"),
             (service.CreateNotAllowed, 422, "create_not_allowed"))


def _decide(db: Session, fn, *args, **kwargs):
    """Run a service decision and commit. Business refusals roll back, except target_occupied:
    the service flushed its occupancy event after the savepoint rolled back, so that is committed."""
    try:
        link = fn(db, *args, **kwargs)
    except service.TargetOccupied:
        db.commit()
        raise HTTPException(status_code=409, detail="target_occupied")
    except Exception as exc:
        db.rollback()
        for cls, status, code in _REFUSALS:
            if isinstance(exc, cls):
                raise HTTPException(status_code=status, detail=code)
        raise
    db.commit()
    return link


def _actor_id(request: Request, db: Session) -> int:
    return resolve_request_user(db, request).id


@router.post("/links/{link_id}/confirm")
def confirm(link_id: int, body: ConfirmBody, request: Request, db: Session = Depends(get_db)):
    link = _decide(db, service.confirm_link, link_id, body.candidate_internal_key,
                   actor_user_id=_actor_id(request, db))
    return {"id": link.id, "status": link.status, "internal_key": link.internal_key}


@router.post("/links/{link_id}/reject")
def reject(link_id: int, request: Request, db: Session = Depends(get_db)):
    link = _decide(db, service.reject_link, link_id, actor_user_id=_actor_id(request, db))
    return {"id": link.id, "status": link.status}


@router.post("/links/{link_id}/create")
def create(link_id: int, request: Request, db: Session = Depends(get_db)):
    link = _decide(db, service.create_new_link, link_id, actor_user_id=_actor_id(request, db))
    return {"id": link.id, "status": link.status, "internal_key": link.internal_key}


@router.post("/links/{link_id}/review-conflict")
def review_conflict(link_id: int, request: Request, db: Session = Depends(get_db)):
    actor = _actor_id(request, db)
    try:
        link = service.review_conflict(db, link_id, actor_user_id=actor)
    except service.LinkNotFound:
        db.rollback()
        raise HTTPException(status_code=404, detail="not_found")
    except service.AlreadyDecided:
        db.rollback()
        raise HTTPException(status_code=409, detail="no_conflict")
    db.commit()
    return {"id": link.id, "conflict_reviewed": True}
