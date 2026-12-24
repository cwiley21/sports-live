"""Identity reconciliation of nflverse reference entities with the app (exact ESPN crosswalk only).

Players, teams and games link through the Phase 11 linking service (`link_record`, provider
"nflverse", crosswalk {"espn": id}); there is no fuzzy matching here. Entities that predate the
app's first NFL season are counted as outside_app_history and never passed to the linker, so
they cannot flood the admin review queue. Read helpers resolve through provider_id_links on every
call (admin re-points take effect); nothing is denormalised onto nflverse tables. Nothing here
commits: the caller owns the transaction.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.linking.keys import DECIDED_STATUSES, espn_key, parse_internal_key
from src.linking.records import ProviderRecord
from src.linking.service import link_record
from src.models import (Game, NflverseAsset, NflverseGame, NflversePlayer, ProviderIdLink,
                        ProviderLinkEvent)
from src.nflverse.teams import NFL_TEAM_ESPN_ID, UnknownTeamCode, normalise_abbr, resolve_team

PROVIDER = "nflverse"
SPORT = "nfl"
REPORT_KEY = "identity"
ENTITY_TYPES = ("player", "team", "game")
COUNT_KEYS = ("linked", "quarantined", "outside_app_history", "not_in_app", "unchanged", "conflict")


@dataclass
class IdentityReport:
    counts: dict = field(default_factory=lambda: {
        t: {k: 0 for k in COUNT_KEYS} for t in ENTITY_TYPES})

    def bump(self, entity_type: str, key: str) -> None:
        self.counts[entity_type][key] += 1

    def to_dict(self) -> dict:
        return {t: dict(c) for t, c in self.counts.items()}


def app_first_season(db: Session) -> Optional[int]:
    return db.scalar(select(func.min(Game.season)).where(Game.sport == SPORT))


def _date(value) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


def _tally(report: IdentityReport, entity_type: str, outcome: str) -> None:
    key = {"auto": "linked", "quarantined": "quarantined", "unchanged": "unchanged",
           "conflict": "conflict", "invalidated": "quarantined"}[outcome]
    report.bump(entity_type, key)


def _link_teams(db: Session, codes, now: datetime, report: IdentityReport) -> None:
    for code in sorted(codes):
        try:
            espn_id = resolve_team(code)
        except UnknownTeamCode:
            report.bump("team", "outside_app_history")
            continue
        rec = ProviderRecord(provider=PROVIDER, sport=SPORT, entity_type="team", provider_key=code,
                             name=code, team_abbr=normalise_abbr(code), crosswalk={"espn": espn_id},
                             as_of_date=now.date())
        _tally(report, "team", link_record(db, rec, now=now).outcome)


def _app_has_player(db: Session, espn_id: str) -> bool:
    from src.models import Player
    return db.scalar(select(Player.id).where(Player.espn_id == str(espn_id), Player.sport == SPORT)
                     .limit(1)) is not None


def _player_in_scope(db: Session, p: NflversePlayer, first: Optional[int]) -> bool:
    if first is None:
        return False
    if p.last_season is not None and p.last_season >= first:
        return True
    # older players only when the app already knows the exact ESPN id (harmless, never floods)
    return bool(p.espn_id) and _app_has_player(db, p.espn_id)


def _drop_undecided_quarantine(db: Session, gsis_id: str) -> None:
    """Remove a machine-made quarantine row for a player the app does not have.

    Only rows no admin has acted on (status quarantined, never decided, not locked) are removed,
    together with their events. Rows created before this rule existed are cleaned up this way.
    """
    link = db.execute(select(ProviderIdLink).where(
        ProviderIdLink.provider == PROVIDER, ProviderIdLink.sport == SPORT,
        ProviderIdLink.entity_type == "player", ProviderIdLink.provider_key == gsis_id,
        ProviderIdLink.status == "quarantined", ProviderIdLink.decided_by.is_(None),
        ProviderIdLink.locked.is_(False))).scalar_one_or_none()
    if link is None:
        return
    db.query(ProviderLinkEvent).filter(ProviderLinkEvent.link_id == link.id).delete(
        synchronize_session=False)
    db.delete(link)
    db.flush()


def _link_players(db: Session, first: Optional[int], now: datetime, report: IdentityReport) -> None:
    for p in db.execute(select(NflversePlayer).order_by(NflversePlayer.gsis_id)).scalars():
        if not _player_in_scope(db, p, first):
            report.bump("player", "outside_app_history")
            continue
        if p.espn_id and not _app_has_player(db, p.espn_id):
            # nflverse knows the ESPN id, but the app has no page for that player (linemen,
            # long snappers, depth players never seen in a box score). Nothing to review: the
            # crosswalk links it automatically on a later run once the player exists.
            _drop_undecided_quarantine(db, p.gsis_id)
            report.bump("player", "not_in_app")
            continue
        rec = ProviderRecord(
            provider=PROVIDER, sport=SPORT, entity_type="player", provider_key=p.gsis_id, name=p.name,
            team_abbr=p.latest_team, position=p.position, birth_date=_date(p.birth_date),
            crosswalk={"espn": p.espn_id} if p.espn_id else {}, as_of_date=now.date())
        _tally(report, "player", link_record(db, rec, now=now).outcome)


def _link_games(db: Session, first: Optional[int], now: datetime, report: IdentityReport) -> None:
    from src.nflverse.duplicates import duplicate_espn_ids

    dup_by_season: dict = {}
    for g in db.execute(select(NflverseGame).order_by(NflverseGame.game_id)).scalars():
        if first is None or g.season < first:
            report.bump("game", "outside_app_history")
            continue
        if g.season not in dup_by_season:
            dup_by_season[g.season] = duplicate_espn_ids(db, g.season)
        # Shared duplicate rule (WR-05): a duplicate ESPN id is quarantined, as in the seed job.
        duplicate = bool(g.espn) and g.espn in dup_by_season[g.season]
        day = _date(g.gameday)
        rec = ProviderRecord(
            provider=PROVIDER, sport=SPORT, entity_type="game", provider_key=g.game_id,
            name=f"{g.away_team} @ {g.home_team}", team_abbr=g.home_team,
            crosswalk={"espn": g.espn} if g.espn and not duplicate else {}, as_of_date=day,
            extra={"game_date": day.isoformat() if day else None,
                   "home_team_abbr": g.home_team, "away_team_abbr": g.away_team})
        _tally(report, "game", link_record(db, rec, now=now).outcome)


def link_reference(db: Session, now: datetime) -> IdentityReport:
    first = app_first_season(db)
    report = IdentityReport()
    codes = set(NFL_TEAM_ESPN_ID) - {"LA", "WAS"}
    _link_teams(db, codes, now, report)
    _link_players(db, first, now, report)
    _link_games(db, first, now, report)
    return report


# ------------------------------------------------------------------ read side (DB only)

def _decided(entity_type: str):
    return select(ProviderIdLink).where(
        ProviderIdLink.provider == PROVIDER, ProviderIdLink.sport == SPORT,
        ProviderIdLink.entity_type == entity_type, ProviderIdLink.status.in_(DECIDED_STATUSES),
        ProviderIdLink.internal_key.is_not(None))


def _provider_key_for_espn(db: Session, entity_type: str, espn_id) -> Optional[str]:
    row = db.execute(_decided(entity_type).where(ProviderIdLink.internal_key == espn_key(espn_id))
                     .order_by(ProviderIdLink.id).limit(1)).scalar_one_or_none()
    return row.provider_key if row is not None else None


def gsis_for_espn_player(db: Session, espn_id) -> Optional[str]:
    return _provider_key_for_espn(db, "player", espn_id)


def nfl_game_for_espn(db: Session, espn_game_id) -> Optional[str]:
    return _provider_key_for_espn(db, "game", espn_game_id)


def nfl_team_for_espn(db: Session, espn_team_id) -> Optional[str]:
    code = _provider_key_for_espn(db, "team", espn_team_id)
    return normalise_abbr(code) if code else None


def espn_player_for_gsis(db: Session, gsis_id: str) -> Optional[str]:
    link = db.execute(_decided(entity_type="player").where(
        ProviderIdLink.provider_key == str(gsis_id))).scalar_one_or_none()
    if link is None:
        return None
    try:
        kind, ident = parse_internal_key(link.internal_key)
    except ValueError:
        return None
    return ident if kind == "espn" else None


# ------------------------------------------------------------------ report persistence

def _ref_asset(db: Session, create: bool) -> Optional[NflverseAsset]:
    asset = db.get(NflverseAsset, ("ref", "all"))
    if asset is None and create:
        asset = NflverseAsset(dataset="ref", partition="all", state="pending", generation=0)
        db.add(asset)
    return asset


def persist_report(db: Session, report: IdentityReport) -> None:
    """Store counts under report_json['identity'] of the ref:all asset (other keys preserved)."""
    asset = _ref_asset(db, True)
    data = json.loads(asset.report_json) if asset.report_json else {}
    data[REPORT_KEY] = report.to_dict()
    asset.report_json = json.dumps(data)
    db.flush()


def load_report(db: Session) -> Optional[dict]:
    asset = _ref_asset(db, False)
    if asset is None or not asset.report_json:
        return None
    return json.loads(asset.report_json).get(REPORT_KEY)
