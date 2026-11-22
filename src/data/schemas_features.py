"""Pydantic schemas for ESPN team-schedule/roster responses - a validation gate at the fetch
boundary, used by src/data/features.py. Existing call sites keep parsing the original raw dict
afterward rather than the validated/dumped model (see src/data/schemas_espn.py for rationale).
"""
from typing import Any, Optional

from pydantic import BaseModel, ValidationError


class FeatureDataError(Exception):
    """Raised when an ESPN schedule/roster response fails schema validation."""


class ScheduleTeam(BaseModel):
    id: Optional[str] = None


class ScheduleCompetitor(BaseModel):
    team: ScheduleTeam = ScheduleTeam()
    score: Optional[Any] = None
    winner: Optional[bool] = None


class ScheduleStatusType(BaseModel):
    state: Optional[str] = None


class ScheduleStatus(BaseModel):
    type: ScheduleStatusType = ScheduleStatusType()


class ScheduleCompetition(BaseModel):
    status: ScheduleStatus = ScheduleStatus()
    competitors: list[ScheduleCompetitor] = []


class ScheduleEvent(BaseModel):
    competitions: list[ScheduleCompetition] = []


class TeamSchedule(BaseModel):
    events: list[ScheduleEvent] = []


class RosterAthlete(BaseModel):
    id: Optional[str] = None
    displayName: Optional[str] = None


class RosterGroup(BaseModel):
    items: list[RosterAthlete] = []


class TeamRoster(BaseModel):
    athletes: list[RosterGroup] = []


def validate_schedule(data: dict) -> TeamSchedule:
    """Raise FeatureDataError if `data` doesn't look like an ESPN team-schedule payload."""
    try:
        return TeamSchedule.model_validate(data)
    except ValidationError as exc:
        raise FeatureDataError(f"Malformed ESPN team-schedule response: {exc}") from exc


def validate_roster(data: dict) -> TeamRoster:
    """Raise FeatureDataError if `data` doesn't look like an ESPN roster payload."""
    try:
        return TeamRoster.model_validate(data)
    except ValidationError as exc:
        raise FeatureDataError(f"Malformed ESPN roster response: {exc}") from exc
