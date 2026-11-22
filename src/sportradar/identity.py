"""Identity linking of Sportradar NBA teams and players with the app (Phase 11 rules only).

Teams link only through the reviewed ESPN crosswalk table (`teams.verify_pair`); players link only
through the Phase 11 exact profile (folded name, team, position, birth date) inside `link_record`.
Everything else is quarantined, never guessed. Sportradar players the app has no plausible match
for are counted `not_in_app` and never reach the linker, so they cannot flood the admin queue.
Nothing here commits: the caller owns the transaction.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Optional

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from src.ingest.parse_util import fold_name
from src.linking.keys import DECIDED_STATUSES
from src.linking.matcher import generate_player_candidates, match_player
from src.linking.records import ProviderRecord
from src.linking.service import LinkResult, link_record
from src.models import Player, ProviderIdLink, ProviderLinkEvent
from src.providers.sportradar import teams

PROVIDER = "sportradar"
SPORT = "nba"
ENTITY_TYPES = ("player", "team")
COUNT_KEYS = ("linked", "quarantined", "not_in_app", "unchanged", "conflict", "deferred")
MAX_QUARANTINE_PER_RUN = 50
# Sportradar player records describe the *current* roster, so they are compared with the app's
# current roster team. A dated record would make the matcher use the player's latest stat line,
# which still shows the old team for a traded player who has not played for the new one yet.
ROSTER_AS_OF = None

_POSITIONS = {"PG": "G", "SG": "G", "SF": "F", "PF": "F", "C": "C", "G": "G", "F": "F"}


@dataclass
class IdentityReport:
    counts: dict = field(default_factory=lambda: {
        t: {k: 0 for k in COUNT_KEYS} for t in ENTITY_TYPES})

    def bump(self, entity_type: str, key: str) -> None:
        self.counts[entity_type][key] += 1

    def to_dict(self) -> dict:
        return {t: dict(c) for t, c in self.counts.items()}

    def merge(self, other: "IdentityReport") -> None:
        for t, c in other.counts.items():
            for k, v in c.items():
                self.counts[t][k] += v


def map_position(primary_position, position=None) -> Optional[str]:
    """Map a Sportradar position to the app's G/F/C vocabulary; hybrids and unknowns give None."""
    for raw in (primary_position, position):
        key = raw.strip().upper() if isinstance(raw, str) else ""
        if key in _POSITIONS:
            return _POSITIONS[key]
    return None


# Sportradar and ESPN group wings and bigs differently (an ESPN "G" can be a Sportradar "F"), so
# for Sportradar a position in the same or an adjacent group counts as agreeing. G and C never do.
_POSITION_GROUP = {"PG": "G", "SG": "G", "G": "G", "SF": "F", "PF": "F", "F": "F", "C": "C"}
_COMPATIBLE_GROUPS = {frozenset("G"), frozenset("F"), frozenset("C"),
                      frozenset("GF"), frozenset("FC")}
_PROFILE_FIELDS = {"name", "birth_date", "team"}


def positions_compatible(provider_pos: Optional[str], app_pos: Optional[str]) -> bool:
    a = _POSITION_GROUP.get((provider_pos or "").strip().upper())
    b = _POSITION_GROUP.get((app_pos or "").strip().upper())
    return a is not None and b is not None and frozenset((a, b)) in _COMPATIBLE_GROUPS


def align_position(db: Session, rec: ProviderRecord) -> ProviderRecord:
    """Adopt the app player's position when it is the only thing keeping an exact match apart.

    Applies only when strict matching does not auto-link and exactly one candidate agrees on folded
    name, birth date and team (via the linked team) with a compatible position group. The adjusted
    record then passes the unchanged Phase 11 exact-profile rule; every other case is left alone.
    """
    if rec.position is None or match_player(db, rec).kind == "auto":
        return rec
    hits = [c for c in generate_player_candidates(db, rec)
            if _PROFILE_FIELDS <= set(c.matched_on) and "position" not in c.matched_on
            and positions_compatible(rec.position, c.position)]
    if len(hits) != 1:
        return rec
    # The matcher sees the app's position; the stored snapshot keeps Sportradar's own position as
    # provider_position (display/audit only, never part of the identity comparison).
    return replace(rec, position=hits[0].position,
                   extra={**(rec.extra or {}), "provider_position": rec.position})


def _tally(report: IdentityReport, entity_type: str, outcome: str) -> None:
    key = {"auto": "linked", "quarantined": "quarantined", "unchanged": "unchanged",
           "conflict": "conflict", "invalidated": "quarantined"}[outcome]
    report.bump(entity_type, key)


def _usable_key(result: LinkResult) -> Optional[str]:
    link = result.link
    if link.status in DECIDED_STATUSES and link.internal_key:
        return link.internal_key
    return None


def _date(value) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


def link_team(db: Session, team_row: dict, report: IdentityReport,
              now: Optional[datetime] = None) -> Optional[str]:
    """Link one Sportradar team through the reviewed crosswalk; UnknownTeamCode propagates."""
    now = now or datetime.utcnow()
    espn_id = teams.verify_pair(team_row["reference"], team_row["alias"])
    rec = ProviderRecord(
        provider=PROVIDER, sport=SPORT, entity_type="team", provider_key=team_row["uuid"],
        name=team_row.get("name") or team_row["alias"], team_abbr=team_row["alias"],
        crosswalk={"espn": espn_id}, as_of_date=now.date())
    result = link_record(db, rec, now=now)
    _tally(report, "team", result.outcome)
    return _usable_key(result)


# ------------------------------------------------------------------ read side (DB only)

def _usable_links(db: Session, entity_type: str):
    return select(ProviderIdLink).where(
        ProviderIdLink.provider == PROVIDER, ProviderIdLink.sport == SPORT,
        ProviderIdLink.entity_type == entity_type, ProviderIdLink.status.in_(DECIDED_STATUSES),
        ProviderIdLink.internal_key.is_not(None))


def team_entity_key(db: Session, team_uuid: str) -> Optional[str]:
    link = db.execute(_usable_links(db, "team").where(
        ProviderIdLink.provider_key == str(team_uuid))).scalar_one_or_none()
    return link.internal_key if link is not None else None


def player_entity_keys(db: Session, player_uuids) -> dict[str, str]:
    wanted = [str(u) for u in player_uuids]
    if not wanted:
        return {}
    out: dict[str, str] = {}
    for i in range(0, len(wanted), 500):
        rows = db.execute(_usable_links(db, "player").where(
            ProviderIdLink.provider_key.in_(wanted[i:i + 500]))).scalars()
        out.update({r.provider_key: r.internal_key for r in rows})
    return out


# ------------------------------------------------------------------ roster linking

def _like_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _app_has_player(db: Session, folded: str, birth_date: Optional[date]) -> bool:
    """A plausible app player: same folded name, or same birth date AND same folded last name.

    A birth date alone is shared by many NBA players (and historical rows), so it let almost
    everyone through. Pairing it with the last name still admits first-name variants (a nickname
    vs a full first name) for the admin to review. With no name at all, birth date is all there is.
    """
    clauses = []
    if folded:
        clauses.append(Player.search_name == folded)
        if birth_date is not None:
            last = folded.split()[-1]
            clauses.append(and_(
                Player.birth_date == birth_date,
                or_(Player.search_name == last,
                    Player.search_name.like(f"% {_like_escape(last)}", escape="\\"))))
    elif birth_date is not None:
        clauses.append(Player.birth_date == birth_date)
    if not clauses:
        return False
    return db.scalar(select(Player.id).where(Player.sport == SPORT, or_(*clauses)).limit(1)) is not None


def _drop_undecided_quarantine(db: Session, player_uuid: str) -> None:
    """Remove a machine-made quarantine row (never decided, not locked) with its events."""
    link = db.execute(select(ProviderIdLink).where(
        ProviderIdLink.provider == PROVIDER, ProviderIdLink.sport == SPORT,
        ProviderIdLink.entity_type == "player", ProviderIdLink.provider_key == player_uuid,
        ProviderIdLink.status == "quarantined", ProviderIdLink.decided_by.is_(None),
        ProviderIdLink.locked.is_(False))).scalar_one_or_none()
    if link is None:
        return
    db.query(ProviderLinkEvent).filter(ProviderLinkEvent.link_id == link.id).delete(
        synchronize_session=False)
    db.delete(link)
    db.flush()


def _has_link(db: Session, player_uuid: str) -> bool:
    return db.scalar(select(ProviderIdLink.id).where(
        ProviderIdLink.provider == PROVIDER, ProviderIdLink.sport == SPORT,
        ProviderIdLink.entity_type == "player",
        ProviderIdLink.provider_key == player_uuid).limit(1)) is not None


def link_roster(db: Session, roster_row: dict, report: IdentityReport,
                now: Optional[datetime] = None) -> dict[str, str]:
    """Link a roster's players; returns {player_uuid: internal_key} for usable links only.

    The record's team_key is the Sportradar team uuid, which the matcher resolves through the
    already-linked (reviewed crosswalk) team row to an ESPN team id; an unlinked team therefore
    never produces an auto link.
    """
    now = now or datetime.utcnow()
    team_uuid = roster_row["team"]["uuid"]
    keys: dict[str, str] = {}
    created_quarantine = 0
    for player in roster_row.get("players", []):
        uuid = player["uuid"]
        name = player.get("full_name")
        birth = _date(player.get("birth_date"))
        folded = fold_name(name) if name else ""
        if not _app_has_player(db, folded, birth):
            _drop_undecided_quarantine(db, uuid)
            report.bump("player", "not_in_app")
            continue
        rec = ProviderRecord(
            provider=PROVIDER, sport=SPORT, entity_type="player", provider_key=uuid, name=name,
            team_key=team_uuid, birth_date=birth,
            position=map_position(player.get("primary_position"), player.get("position")),
            as_of_date=ROSTER_AS_OF)
        rec = align_position(db, rec)
        if (created_quarantine >= MAX_QUARANTINE_PER_RUN and not _has_link(db, uuid)
                and match_player(db, rec).kind != "auto"):
            report.bump("player", "deferred")
            continue
        result = link_record(db, rec, now=now)
        _tally(report, "player", result.outcome)
        if result.created and result.outcome == "quarantined":
            created_quarantine += 1
        key = _usable_key(result)
        if key:
            keys[uuid] = key
    return keys


# ------------------------------------------------------------------ offline re-check

def _record_from_snapshot(link: ProviderIdLink) -> Optional[ProviderRecord]:
    try:
        snap = json.loads(link.provider_snapshot_json or "{}")
    except ValueError:
        return None
    if not snap.get("name"):
        return None
    return ProviderRecord(
        provider=PROVIDER, sport=SPORT, entity_type="player", provider_key=link.provider_key,
        # Start from what Sportradar reported; align_position re-applies any adjustment.
        name=snap["name"], team_key=snap.get("team_key"),
        position=snap.get("provider_position") or snap.get("position"),
        birth_date=_date(snap.get("birth_date")), as_of_date=ROSTER_AS_OF)


def relink_quarantined(db: Session, now: Optional[datetime] = None) -> dict:
    """Re-match quarantined, unlocked Sportradar players from their stored snapshots.

    The app's ESPN roster sweep moves players between teams (trades, signings) far more often
    than the 30-day Sportradar roster import runs, so a player quarantined for a team mismatch
    can become an exact match without any new Sportradar data. This uses stored data only (no
    API calls), never touches decided or locked links, and does not commit.
    """
    now = now or datetime.utcnow()
    counts = {"checked": 0, "linked": 0, "still_quarantined": 0}
    links = db.execute(select(ProviderIdLink).where(
        ProviderIdLink.provider == PROVIDER, ProviderIdLink.sport == SPORT,
        ProviderIdLink.entity_type == "player", ProviderIdLink.status == "quarantined",
        ProviderIdLink.locked.is_(False))).scalars().all()
    for link in links:
        rec = _record_from_snapshot(link)
        if rec is None:
            continue
        counts["checked"] += 1
        result = link_record(db, align_position(db, rec), now=now)
        if result.link.status in DECIDED_STATUSES:
            counts["linked"] += 1
        else:
            counts["still_quarantined"] += 1
    return counts
