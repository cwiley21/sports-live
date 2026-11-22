"""Pydantic schemas for ESPN scoreboard/summary responses - a validation gate at the fetch
boundary, shared by src/data/nfl.py and src/data/nba.py (both ESPN endpoints share this shape).

These models are used ONLY to validate (raise on malformed shape); existing call sites keep
parsing the original raw dict afterward rather than the validated/dumped model, so optional-field
defaults introduced by Pydantic never leak into the existing .get(key, default) parsing logic.
"""
from typing import Any, Optional

from pydantic import BaseModel, ValidationError


class ESPNDataError(Exception):
    """Raised when an ESPN response fails schema validation."""


class ESPNTeam(BaseModel):
    id: Optional[str] = None
    displayName: Optional[str] = None
    abbreviation: Optional[str] = None


class ESPNCompetitor(BaseModel):
    team: ESPNTeam = ESPNTeam()
    score: Optional[Any] = None
    homeAway: Optional[str] = None
    winner: Optional[bool] = None


class ESPNStatusType(BaseModel):
    state: Optional[str] = None
    detail: Optional[str] = None
    description: Optional[str] = None


class ESPNStatus(BaseModel):
    type: ESPNStatusType = ESPNStatusType()
    period: Optional[int] = None
    displayClock: Optional[str] = None


class ESPNCompetition(BaseModel):
    competitors: list[ESPNCompetitor] = []
    status: ESPNStatus = ESPNStatus()


class ESPNScoreboardEvent(BaseModel):
    id: str
    date: Optional[str] = None
    competitions: list[ESPNCompetition] = []
    status: ESPNStatus = ESPNStatus()


class ESPNScoreboard(BaseModel):
    events: list[ESPNScoreboardEvent] = []


class ESPNSummaryHeader(BaseModel):
    competitions: list[ESPNCompetition] = []


class ESPNSummary(BaseModel):
    header: ESPNSummaryHeader = ESPNSummaryHeader()


def validate_scoreboard(data: dict) -> ESPNScoreboard:
    """Raise ESPNDataError if `data` doesn't look like an ESPN scoreboard payload."""
    try:
        return ESPNScoreboard.model_validate(data)
    except ValidationError as exc:
        raise ESPNDataError(f"Malformed ESPN scoreboard response: {exc}") from exc


def validate_summary(data: dict) -> ESPNSummary:
    """Raise ESPNDataError if `data` doesn't look like an ESPN game-summary payload."""
    try:
        return ESPNSummary.model_validate(data)
    except ValidationError as exc:
        raise ESPNDataError(f"Malformed ESPN summary response: {exc}") from exc
