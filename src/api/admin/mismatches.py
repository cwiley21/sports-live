"""Settlement mismatch triage endpoints (D-08). Writes only mismatch status and its event rows."""
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.core.database import get_db
from src.core.identity import resolve_request_user
from src.models import ProviderHealth, SettlementMismatch, User
from src.providers import registry as provider_registry
from src.settlement import mismatch

router = APIRouter()

StatusFilter = Literal["open", "acknowledged", "dismissed", "all"]


class StatusBody(BaseModel):
    status: Literal["open", "acknowledged", "dismissed"]


def _provider_label(key: str) -> str:
    try:
        return provider_registry.get_provider(key).label
    except KeyError:
        return key


def _username(db: Session, user_id: Optional[int]) -> Optional[str]:
    user = db.get(User, user_id) if user_id is not None else None
    return user.username if user is not None else None


def _item(db: Session, m: SettlementMismatch) -> dict:
    return {
        "id": m.id, "sport": m.sport, "espn_game_id": m.espn_game_id,
        "home": m.home_label, "away": m.away_label, "detected_at": m.detected_at,
        "espn_final": {"home_score": m.espn_home_score, "away_score": m.espn_away_score},
        "other_final": {"home_score": m.other_home_score, "away_score": m.other_away_score},
        "other_provider": m.other_provider, "other_provider_label": _provider_label(m.other_provider),
        "mismatch_status": m.status, "updated_by": _username(db, m.updated_by),
        "updated_at": m.updated_at,
    }


@router.get("/mismatches")
def get_mismatches(status: StatusFilter = Query("open"), db: Session = Depends(get_db)):
    query = select(SettlementMismatch).order_by(SettlementMismatch.detected_at.desc(),
                                                SettlementMismatch.id.desc())
    if status != "all":
        query = query.where(SettlementMismatch.status == status)
    rows = db.execute(query).scalars().all()
    any_row = db.execute(select(SettlementMismatch.id).limit(1)).first() is not None
    any_health = db.execute(select(ProviderHealth.provider).where(
        ProviderHealth.job_type == "compare_finals").limit(1)).first() is not None
    return {"has_any_comparison": any_row or any_health, "items": [_item(db, m) for m in rows]}


@router.post("/mismatches/{mismatch_id}/status")
def set_status(mismatch_id: int, body: StatusBody, request: Request, db: Session = Depends(get_db)):
    actor = resolve_request_user(db, request)
    try:
        row = mismatch.set_mismatch_status(db, mismatch_id, body.status, actor_user_id=actor.id)
        db.commit()
    except mismatch.MismatchNotFound:
        db.rollback()
        raise HTTPException(status_code=404, detail="not_found")
    except mismatch.MismatchTransitionError:
        db.rollback()
        raise HTTPException(status_code=409, detail="invalid_transition")
    except Exception:
        db.rollback()
        raise
    return _item(db, row)
