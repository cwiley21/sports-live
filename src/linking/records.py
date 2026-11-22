"""Plain data carriers for provider records, match candidates and match outcomes."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Optional


@dataclass(frozen=True)
class ProviderRecord:
    provider: str
    sport: str
    entity_type: str  # player | team | game
    provider_key: str
    name: Optional[str] = None
    team_key: Optional[str] = None
    team_abbr: Optional[str] = None
    position: Optional[str] = None
    birth_date: Optional[date] = None
    crosswalk: dict = field(default_factory=dict)  # provider-published ids, e.g. {"espn": "P1"}
    as_of_date: Optional[date] = None
    extra: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Candidate:
    internal_key: str
    name: Optional[str]
    team: Optional[str]
    position: Optional[str]
    birth_date: Optional[date]
    ids: list = field(default_factory=list)  # [{"label": "ESPN ID", "value": "P1"}]
    matched_on: list = field(default_factory=list)  # name|team|birth_date|position|crosswalk_id


@dataclass(frozen=True)
class MatchOutcome:
    kind: str  # "auto" | "quarantine"
    internal_key: Optional[str] = None
    rule: str = "none"  # crosswalk_id | exact_profile | none
    candidates: list = field(default_factory=list)
    reason: Optional[str] = None
