"""Pydantic schema for The Odds API events response - a validation gate at the fetch boundary,
used by src/data/odds.py. Validates the `h2h` events list shape (stable across requests); the
existing call sites keep parsing the original raw list afterward rather than the validated/dumped
model (see src/data/schemas_espn.py for the same rationale).
"""
from typing import Any, Optional

from pydantic import BaseModel, TypeAdapter, ValidationError


class OddsDataError(Exception):
    """Raised when an Odds API response fails schema validation."""


class OddsOutcome(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    price: Optional[Any] = None
    point: Optional[Any] = None


class OddsMarket(BaseModel):
    key: Optional[str] = None
    outcomes: list[OddsOutcome] = []


class OddsBookmaker(BaseModel):
    key: Optional[str] = None
    markets: list[OddsMarket] = []


class OddsAPIEvent(BaseModel):
    id: Optional[str] = None
    home_team: Optional[str] = None
    away_team: Optional[str] = None
    bookmakers: list[OddsBookmaker] = []


_EVENTS_LIST_ADAPTER = TypeAdapter(list[OddsAPIEvent])


def validate_odds_events(data: Any) -> list[OddsAPIEvent]:
    """Raise OddsDataError if `data` isn't a list of Odds-API-shaped events."""
    try:
        return _EVENTS_LIST_ADAPTER.validate_python(data)
    except ValidationError as exc:
        raise OddsDataError(f"Malformed Odds API events response: {exc}") from exc
