"""Season-scope mirror of NFL analytics values into Phase 11 analytics_values (provenance only).

REG Season values for linked players and all teams are written through store.write_value (the
only writer; the table is append-only). Unlinked players are never mirrored. L5/L10, percentiles
and cohorts are derived views and are not stored. API numbers still come from the typed tables.
Nothing here commits: the caller owns the transaction.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from sqlalchemy.orm import Session

from src.analytics import store
from src.analytics.nfl import queries as q
from src.analytics.nfl import team_queries as tq
from src.analytics.nfl.catalog import CATALOG, first_ftn_season, first_ryoe_season
from src.analytics.nfl.player_queries import RB_EXTRA
from src.linking.keys import parse_internal_key
from src.models import ProviderIdLink
from src.nflverse import identity
from src.nflverse.teams import NFL_TEAM_ESPN_ID, normalise_abbr

SOURCE_KEY = "nflverse"
SEASON_TYPE = "REG"
_PARTITION = {"pbp": "pbp:{season}", "published": "stats:{season}", "ngs": "ngs:all", "ftn": "ftn:{season}"}


@dataclass
class MirrorResult:
    inserted: int = 0
    unchanged: int = 0
    corrected: int = 0
    skipped_unlinked: int = 0
    skipped_nonfinite: int = 0
    by_group: dict = field(default_factory=dict)  # catalog group -> values written (new or corrected)

    def _count(self, group: str, res) -> None:
        if res.reason == "unchanged":
            self.unchanged += 1
            return
        if res.reason == "correction":
            self.corrected += 1
        else:
            self.inserted += 1
        self.by_group[group] = self.by_group.get(group, 0) + 1


def _linked_players(db: Session) -> dict:
    """{gsis: espn id} for decided nflverse player links that point at an ESPN player."""
    out = {}
    for link in db.execute(identity._decided("player").order_by(ProviderIdLink.id)).scalars():
        try:
            kind, ident = parse_internal_key(link.internal_key)
        except ValueError:
            continue
        if kind == "espn":
            out.setdefault(link.provider_key, ident)
    return out


def _as_of(db: Session, key: str, season: int) -> Optional[datetime]:
    text = q.asset_as_of(db, key, season)
    return datetime.fromisoformat(text) if text else None


def _write(db, res: MirrorResult, key, entity_type, espn_id, value, n, season, now, job_id) -> None:
    entry = CATALOG[key]
    if value is None or not math.isfinite(float(value)):
        res.skipped_nonfinite += 1
        return
    ref = "nflverse:" + _PARTITION[entry.source_kind].format(season=season)
    out = store.write_value(db, store.AnalyticsValueIn(
        metric_key=key, source_key=SOURCE_KEY, sport="nfl", entity_type=entity_type,
        entity_key=f"espn:{espn_id}", scope="season", period_key=str(season), value_num=float(value),
        sample_size=None if n is None else int(n), source_as_of=_as_of(db, key, season),
        fetched_at=now, available_at=now, source_ref=ref, job_id=job_id))
    res._count(entry.group, out)


def _groups_for(entry) -> tuple:
    extra = ("RB",) if entry.key in RB_EXTRA else ()
    return tuple(entry.position_groups) + extra


def _skip_metric(key: str, season: int) -> bool:
    return key == "ngs_ryoe_per_att" and season < first_ryoe_season


def _mirror_players(db, res, season, now, job_id) -> None:
    linked = _linked_players(db)
    for key, entry in CATALOG.items():
        if entry.entity != "player" or _skip_metric(key, season):
            continue
        seen = set()
        for group in _groups_for(entry):
            coh = q.cohort_for(db, key, season, SEASON_TYPE, "season", group)
            for gsis, value in sorted(coh.all_values.items()):
                if gsis in seen:
                    continue
                seen.add(gsis)
                espn_id = linked.get(gsis)
                if espn_id is None:
                    res.skipped_unlinked += 1
                    continue
                _write(db, res, key, "player", espn_id, value, coh.ns.get(gsis), season, now, job_id)


def _mirror_teams(db, res, season, now, job_id) -> None:
    for key, entry in CATALOG.items():
        if entry.entity != "team":
            continue
        if entry.source_kind == "ftn" and season < first_ftn_season:
            continue
        for team, (value, n) in sorted(tq.team_values(db, key, season, SEASON_TYPE, "season").items()):
            espn_id = NFL_TEAM_ESPN_ID.get(normalise_abbr(team))
            if espn_id is None:
                res.skipped_unlinked += 1
                continue
            _write(db, res, key, "team", espn_id, value, n, season, now, job_id)


def mirror_season(db: Session, season: int, *, now: datetime, job_id: Optional[int] = None) -> MirrorResult:
    """Write REG Season values for linked players and all teams; repeat runs write nothing."""
    q.clear_cohort_cache()  # read the rollups as they are now, not a cached generation
    res = MirrorResult()
    _mirror_players(db, res, int(season), now, job_id)
    _mirror_teams(db, res, int(season), now, job_id)
    return res
