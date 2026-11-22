"""Per-user pinned NFL analytics metrics (D-10). Scoped to the authenticated user only.

GET /analytics/nfl/pins?sport=nfl&scope=player|team -> {"metric_keys": [...]} (guests: empty list)
PUT /analytics/nfl/pins {sport, scope, metric_keys} -> replace-all, 401 for guests, 422 on bad input.
Cookie writes also pass main.csrf_origin_check (Origin / Sec-Fetch-Site); no second scheme here.
"""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from src.analytics.nfl.catalog import CATALOG
from src.core.database import get_db
from src.core.identity import get_optional_user, resolve_request_user
from src.models import UserPinnedMetric

router = APIRouter(prefix="/analytics/nfl", tags=["nfl-analytics"])

MAX_PINS = 8  # A-3: per sport and scope

Sport = Literal["nfl"]
Scope = Literal["player", "team"]


class PinsIn(BaseModel):
    sport: Sport
    scope: Scope
    metric_keys: list[str] = Field(default_factory=list, max_length=MAX_PINS)


class PinsOut(BaseModel):
    metric_keys: list[str]


def pinned_keys_for(db: Session, user, sport: str, scope: str) -> list[str]:
    """Ordered pinned keys for the user (empty for guests). Used by the player and team routes."""
    if user is None:
        return []
    rows = db.execute(
        select(UserPinnedMetric.metric_key)
        .where(UserPinnedMetric.user_id == user.id, UserPinnedMetric.sport == sport,
               UserPinnedMetric.scope == scope)
        .order_by(UserPinnedMetric.position, UserPinnedMetric.id)).all()
    return [r[0] for r in rows]


def _validate(keys: list[str], scope: str) -> None:
    if len(set(keys)) != len(keys):
        raise HTTPException(status_code=422, detail="duplicate_metric_key")
    for key in keys:
        entry = CATALOG.get(key)
        if entry is None:
            raise HTTPException(status_code=422, detail="unknown_metric_key")
        if entry.entity != scope:
            raise HTTPException(status_code=422, detail="metric_scope_mismatch")


@router.get("/pins", response_model=PinsOut)
def get_pins(request: Request, sport: Sport = Query("nfl"), scope: Scope = Query("player"),
             db: Session = Depends(get_db)):
    user = get_optional_user(db, request)
    return {"metric_keys": pinned_keys_for(db, user, sport, scope)}


@router.put("/pins", response_model=PinsOut)
def put_pins(body: PinsIn, request: Request, db: Session = Depends(get_db)):
    user = resolve_request_user(db, request)
    _validate(body.metric_keys, body.scope)
    db.execute(delete(UserPinnedMetric).where(
        UserPinnedMetric.user_id == user.id, UserPinnedMetric.sport == body.sport,
        UserPinnedMetric.scope == body.scope))
    for position, key in enumerate(body.metric_keys):
        db.add(UserPinnedMetric(user_id=user.id, sport=body.sport, scope=body.scope,
                                metric_key=key, position=position))
    db.commit()
    return {"metric_keys": pinned_keys_for(db, user, body.sport, body.scope)}
