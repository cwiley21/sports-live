"""Identity linking of stats.nba.com teams and players with the app (Phase 11 rules only).

Provider key is "nba_stats". Teams link only through the reviewed NBA.com TEAM_ID to ESPN id
crosswalk in `src.nba_analytics.teams` (anything outside the 30 raises UnknownTeamCode). Players
link only through the Phase 11 exact profile (folded name, birth date, position group, team) inside
`link_record`; a missing birth date quarantines (reason `insufficient_profile`), it never links by
name alone. The folded-name lookup in `plausible_candidates` is a pre-filter that keeps obvious
non-matches away from the linker; it never creates a link.

Nothing here commits: the job runner owns the transaction. Nothing here edits src/linking.

Learner note: stats.nba.com says "Guard", ESPN says "PG" or "SG". Both fold to the same group "G",
and the Phase 11 matcher compares position strings exactly, so when everything else agrees we hand
it the ESPN player's own abbreviation (see `align_position`).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.ingest.parse_util import fold_name
from src.linking.keys import DECIDED_STATUSES
from src.linking.matcher import generate_player_candidates, match_player
from src.linking.records import ProviderRecord
from src.linking.service import LinkResult, link_record
from src.models import Player, ProviderIdLink
from src.nba_analytics import teams

PROVIDER = "nba_stats"
SPORT = "nba"
ENTITY_TYPES = ("team", "player")
COUNT_KEYS = ("created", "auto", "confirmed", "quarantined", "deferred", "no_candidate",
              "unchanged", "conflict")
MAX_QUARANTINE_PER_RUN = 50
# stats.nba.com player records describe the current roster, so they are compared with the app's
# current team (no as-of date), like the Sportradar roster import.
ROSTER_AS_OF = None

# stats.nba.com POSITION words (research C5): hybrids map to the first listed group.
_STATS_GROUPS = {"guard": "G", "forward": "F", "center": "C"}
# ESPN position abbreviations. "NA" (and anything else) is excluded: never matched on.
_ESPN_GROUPS = {"PG": "G", "SG": "G", "G": "G", "SF": "F", "PF": "F", "F": "F", "C": "C"}

_ISO_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:$|T|\s)")


@dataclass
class IdentityReport:
    counts: dict = field(default_factory=lambda: {
        t: {k: 0 for k in COUNT_KEYS} for t in ENTITY_TYPES})
    quarantine_created: int = 0  # new quarantine rows this run, for the per-run cap

    def bump(self, entity_type: str, key: str) -> None:
        self.counts[entity_type][key] += 1

    def to_dict(self) -> dict:
        return {t: dict(c) for t, c in self.counts.items()}

    def merge(self, other: "IdentityReport") -> None:
        for t, c in other.counts.items():
            for k, v in c.items():
                self.counts[t][k] += v
        self.quarantine_created += other.quarantine_created


# ------------------------------------------------------------------ small parsers

def map_stats_position(value) -> Optional[str]:
    """stats.nba.com POSITION ("Guard", "Forward-Center", ...) to G/F/C; hybrids use the first
    listed group; blank or unknown gives None."""
    if not isinstance(value, str):
        return None
    first = value.strip().lower().split("-")[0].strip()
    return _STATS_GROUPS.get(first)


def map_espn_position(value) -> Optional[str]:
    """ESPN position abbreviation to G/F/C; "NA" and unknown values give None (excluded)."""
    if not isinstance(value, str):
        return None
    return _ESPN_GROUPS.get(value.strip().upper())


def parse_birthdate(value) -> Optional[date]:
    """"1998-03-12T00:00:00" or "1998-03-12" to a date; None for blank, malformed or implausible."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    match = _ISO_DATE.match(value.strip())
    if match is None:
        return None
    try:
        parsed = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None
    return parsed if parsed.year >= 1900 else None


# ------------------------------------------------------------------ result helpers

def _tally(report: IdentityReport, entity_type: str, result: LinkResult) -> None:
    if result.created:
        report.bump(entity_type, "created")
    outcome = result.outcome
    if outcome == "invalidated":
        outcome = "quarantined"
    report.bump(entity_type, outcome)
    if result.link.status in ("confirmed", "created"):
        report.bump(entity_type, "confirmed")


def _usable_key(result: LinkResult) -> Optional[str]:
    link = result.link
    if link.status in DECIDED_STATUSES and link.internal_key:
        return link.internal_key
    return None


# ------------------------------------------------------------------ teams

def link_team(db: Session, nba_team_id, name: Optional[str], abbr: Optional[str],
              report: IdentityReport, now: Optional[datetime] = None) -> Optional[str]:
    """Link one NBA.com team through the reviewed crosswalk; UnknownTeamCode propagates.

    stats.nba.com has no second team code to cross-check, so the reviewed table is the only
    authority: an id outside the 30 current teams never reaches the linker.
    """
    now = now or datetime.utcnow()
    espn_id = teams.nba_to_espn(nba_team_id)
    rec = ProviderRecord(
        provider=PROVIDER, sport=SPORT, entity_type="team", provider_key=str(nba_team_id),
        name=name or abbr, team_abbr=abbr, crosswalk={"espn": espn_id}, as_of_date=now.date())
    result = link_record(db, rec, now=now)
    _tally(report, "team", result)
    return _usable_key(result)


# ------------------------------------------------------------------ players

def plausible_candidates(db: Session, name: Optional[str], team_abbr: Optional[str]) -> list[Player]:
    """ESPN NBA players with the same folded name who are plausible by team.

    Plausible means the ESPN player's current team abbreviation equals `team_abbr`, or either side
    has no team to compare. This is only a pre-filter so obvious non-matches never reach the
    linker (and cannot flood the review queue); identity itself is decided in `link_record`.
    """
    folded = fold_name(name) if name else ""
    if not folded:
        return []
    players = db.execute(select(Player).where(
        Player.sport == SPORT, Player.search_name == folded).order_by(Player.id)).scalars().all()
    want = (team_abbr or "").strip().lower()
    return [p for p in players
            if not want or not p.current_team_abbr or p.current_team_abbr.strip().lower() == want]


def align_position(db: Session, rec: ProviderRecord) -> ProviderRecord:
    """Adopt the app player's own position string when it is the only thing keeping an exact match apart.

    Applies only when strict matching does not auto-link and exactly one candidate agrees on folded
    name, birth date and team and its ESPN position maps to the same G/F/C group as the record.
    The adjusted record then passes the unchanged Phase 11 exact-profile rule; every other case
    (no birth date, group differs, several candidates) is left alone.
    """
    if rec.position is None or match_player(db, rec).kind == "auto":
        return rec
    needed = {"name", "birth_date", "team"}
    hits = [c for c in generate_player_candidates(db, rec)
            if needed <= set(c.matched_on) and "position" not in c.matched_on
            and map_espn_position(c.position) == rec.position]
    if len(hits) != 1:
        return rec
    return replace(rec, position=hits[0].position,
                   extra={**(rec.extra or {}), "provider_position": rec.position})


def _has_link(db: Session, person_id: str) -> bool:
    return db.scalar(select(ProviderIdLink.id).where(
        ProviderIdLink.provider == PROVIDER, ProviderIdLink.sport == SPORT,
        ProviderIdLink.entity_type == "player",
        ProviderIdLink.provider_key == person_id).limit(1)) is not None


def link_player(db: Session, person_id, display_name: Optional[str], birthdate, position,
                team_nba_id, report: IdentityReport, now: Optional[datetime] = None) -> Optional[str]:
    """Link one stats.nba.com player to an ESPN player by exact profile; returns a usable key.

    Fields are the commonplayerinfo-style values (BIRTHDATE text, POSITION words, TEAM_ID). The
    record reaches `link_record` only when an ESPN player with the same folded name exists on a
    plausible team; otherwise it is counted `no_candidate`. New quarantine rows are capped at
    MAX_QUARANTINE_PER_RUN per report; the remainder is counted `deferred` and retried next run.
    """
    now = now or datetime.utcnow()
    person = str(person_id)
    try:
        espn_team = teams.nba_to_espn(team_nba_id) if team_nba_id not in (None, "") else None
    except teams.UnknownTeamCode:
        espn_team = None  # free agent / special-event id: no team evidence, so the profile is incomplete
    team_abbr = teams.espn_abbr(espn_team) if espn_team else None

    if not plausible_candidates(db, display_name, team_abbr):
        report.bump("player", "no_candidate")
        return None
    rec = ProviderRecord(
        provider=PROVIDER, sport=SPORT, entity_type="player", provider_key=person,
        name=display_name, team_key=str(team_nba_id) if espn_team else None, team_abbr=team_abbr,
        birth_date=parse_birthdate(birthdate), position=map_stats_position(position),
        as_of_date=ROSTER_AS_OF)
    rec = align_position(db, rec)
    if (report.quarantine_created >= MAX_QUARANTINE_PER_RUN and not _has_link(db, person)
            and match_player(db, rec).kind != "auto"):
        report.bump("player", "deferred")
        return None
    result = link_record(db, rec, now=now)
    _tally(report, "player", result)
    if result.created and result.outcome == "quarantined":
        report.quarantine_created += 1
    return _usable_key(result)
