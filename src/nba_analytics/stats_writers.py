"""Apply side of the stats.nba.com jobs: normalized rows into analytics_values and the typed tables.

Every function takes the rows one unit produced and writes them through the caller's session. None
of them commits: the job runner owns the transaction, so rows and the job cursor are saved
together (or not at all) and a failed unit can simply be run again.

Where rows go:
- Season scalars (team and player advanced, on/off) become analytics_values rows through
  store.write_value, source_key "nba_stats", scope "season", period_key from period_key_for
  (REG "2026", postseason "2026:PST"). The store is append-only: an identical value inserts
  nothing, a changed value inserts the next version.
- Lineups and the league zone averages are upserted (ON CONFLICT DO UPDATE) because stats.nba.com
  restates them on every fetch. Shots are inserted with ON CONFLICT DO NOTHING on the natural key,
  so fetching the same team twice never duplicates a shot.

Players are written only when the app has a decided link for them (provider "nba_stats"). The
others are counted, and an unlinked player with a plausible ESPN namesake is returned in
`identity_requests` so the handler can queue a commonplayerinfo lookup (exact profile only, never
a name-only link).

Unit scale: stats.nba.com percent columns are fractions (0.612 for 61.2%), and so is every pct
metric in the registry. The check below rejects a pct value above 1.5, which would mean the feed
drifted to 0-100 (the same trap Sportradar's usage_pct has), instead of writing a number that is
100 times too large.

Learner note (ON CONFLICT): a PRIMARY KEY stops two rows with the same key from existing. Plain
INSERT would raise an error on the second one. "ON CONFLICT DO NOTHING" means skip it quietly;
"ON CONFLICT DO UPDATE" means overwrite the stored row with the new values.
"""
from __future__ import annotations

import math
from datetime import datetime
from typing import Callable, Iterable, Optional

from sqlalchemy.dialects.postgresql import insert

from src.analytics import registry, store
from src.analytics.metrics.nba_sportradar_catalog import period_key_for
from src.linking.keys import resolve_internal
from src.nba_analytics import identity, teams
from src.nba_analytics.models import NbaLineupSeason, NbaShot, NbaShotLeagueZone

SOURCE_KEY = "nba_stats"
SPORT = "nba"
SEASON_TYPE_INT = {"REG": 2, "PST": 3}  # ESPN season_type integers, as in models.py
SHOT_CHUNK = 1000
MAX_IDENTITY_REQUESTS = 40  # per call: bounds how many commonplayerinfo lookups one season unit queues
PCT_SCALE_LIMIT = 1.5  # a "pct" value above this is a 0-100 payload, not a fraction

# (registry metric key, row field)
PLAYER_FIELDS = (("ts_pct", "ts_pct"), ("efg_pct", "efg_pct"), ("usage_pct", "usg_pct"),
                 ("ast_rate", "ast_pct"), ("tov_rate", "tov_pct"))
TEAM_ADVANCED_FIELDS = (("team_off_rating", "off_rating"), ("team_def_rating", "def_rating"),
                        ("team_net_rating", "net_rating"), ("pace", "pace"),
                        ("team_efg_pct", "efg_pct"), ("team_tov_rate", "tov_pct"))
TEAM_FOUR_FACTORS_FIELDS = (("team_opp_efg_pct", "opp_efg_pct"), ("team_opp_tov_rate", "opp_tov_pct"))


def _int_season_type(season_type: str) -> int:
    try:
        return SEASON_TYPE_INT[season_type]
    except (KeyError, TypeError):
        raise ValueError("unsupported season type") from None


def _bump(counts: dict, key: str, by: int = 1) -> None:
    counts[key] = counts.get(key, 0) + by


def numeric_counts(counts: dict) -> dict:
    """The counts without list values (identity_requests), safe to merge into the job cursor."""
    return {k: v for k, v in counts.items() if not isinstance(v, list)}


def resolve_player_key(db, nba_player_id) -> Optional[str]:
    """The internal key (`espn:<id>`, or `canon:<id>` after an admin "create new") of a linked NBA.com player.

    None when the player has no decided link. The writers below store only `espn:` keys (see
    `_PlayerKeys.writable`): every NBA reader finds a player by ESPN id, so a `canon:` entity has no page
    and no box-score rows to compare against.
    """
    ref = resolve_internal(db, "nba_stats", SPORT, "player", nba_player_id)
    return None if ref is None else ref.key


class _PlayerKeys:
    """Per-call memo of resolve_player_key so a player seen in many rows is looked up once."""

    def __init__(self, db) -> None:
        self._db = db
        self._memo: dict = {}

    def get(self, nba_player_id) -> Optional[str]:
        if nba_player_id not in self._memo:
            self._memo[nba_player_id] = resolve_player_key(self._db, nba_player_id)
        return self._memo[nba_player_id]

    def writable(self, counts: dict, nba_player_id) -> Optional[str]:
        """The `espn:<id>` key to write under, or None after counting why the row is skipped.

        `skipped_unlinked`: no decided link. `skipped_non_espn`: linked to a canonical (`canon:`)
        entity, which the NBA readers cannot display (they look values up by ESPN id), so the value
        is not written rather than stored where nothing ever reads it.
        """
        key = self.get(nba_player_id)
        if key is None:
            _bump(counts, "skipped_unlinked")
            return None
        if not key.startswith("espn:"):
            _bump(counts, "skipped_non_espn")
            return None
        return key


def _team_key(nba_team_id) -> Optional[str]:
    try:
        return f"espn:{teams.nba_to_espn(nba_team_id)}"
    except teams.UnknownTeamCode:
        return None


def team_abbr_for(nba_team_id) -> Optional[str]:
    """The ESPN abbreviation of an NBA.com team id, or None when there is no (known) team."""
    if nba_team_id in (None, ""):
        return None
    try:
        return teams.espn_abbr(teams.nba_to_espn(nba_team_id))
    except teams.UnknownTeamCode:
        return None


def _minutes_int(minutes) -> Optional[int]:
    return None if minutes is None else int(round(float(minutes)))


def onoff_period_key(label: int, season_type: str, nba_team_id) -> str:
    """Period key of one team stint's on/off values: '2026:T1610612748' or '2026:PST:T1610612748'.

    teamplayeronoffdetails is fetched one team at a time, so a player traded mid-season appears in
    two team units. Each stint is its own series (the team is part of the period), so one stint
    never overwrites the other and a re-run of a unit changes nothing. Readers pick a stint.
    """
    return f"{period_key_for(label, season_type)}:T{nba_team_id}"


def _put(db, counts: dict, *, metric: str, entity_type: str, entity_key: str, value, sample,
         label: int, season_type: str, ref: str, now: datetime, job_id: Optional[int],
         period: Optional[str] = None) -> None:
    """One write_value call with the finite and scale guards; tallies new/corrected/unchanged."""
    if value is None or not math.isfinite(float(value)):
        _bump(counts, "skipped_nonfinite")
        return
    if registry.get_metric(metric).unit == "pct" and abs(float(value)) > PCT_SCALE_LIMIT:
        _bump(counts, "skipped_scale")  # T-14-26: looks like 0-100, not a fraction
        return
    result = store.write_value(db, store.AnalyticsValueIn(
        metric_key=metric, source_key=SOURCE_KEY, sport=SPORT, entity_type=entity_type,
        entity_key=entity_key, scope="season",
        period_key=period or period_key_for(label, season_type),
        value_num=float(value), sample_size=_minutes_int(sample), fetched_at=now, available_at=now,
        source_ref=ref, job_id=job_id))
    if result.reason == "unchanged":
        _bump(counts, "unchanged")
    elif result.reason == "correction":
        _bump(counts, "corrected")
    else:
        _bump(counts, "new")


# ------------------------------------------------------------------ analytics_values writers

def write_team_rows(db, rows: Iterable[dict], label: int, season_type: str, now: datetime,
                    job_id: Optional[int] = None) -> dict:
    """team_advanced and team_four_factors rows into analytics_values for the 30 current teams."""
    _int_season_type(season_type)
    counts: dict = {}
    rows = list(rows)
    ref = f"nba_stats:season:{label}:{season_type}:leaguedashteamstats"
    # Possessions come with the advanced call only; the four-factors rows of the same unit reuse them.
    poss = {r["nba_team_id"]: r.get("poss") for r in rows if r.get("kind") == "team_advanced"}
    for r in rows:
        kind = r.get("kind")
        if kind == "team_advanced":
            fields = TEAM_ADVANCED_FIELDS
        elif kind == "team_four_factors":
            fields = TEAM_FOUR_FACTORS_FIELDS
        else:
            continue
        key = _team_key(r["nba_team_id"])
        if key is None:
            _bump(counts, "skipped_unknown_team")
            continue
        for metric, field in fields:
            _put(db, counts, metric=metric, entity_type="team", entity_key=key, value=r.get(field),
                 sample=poss.get(r["nba_team_id"]), label=label, season_type=season_type, ref=ref,
                 now=now, job_id=job_id)
    return counts


def write_player_rows(db, rows: Iterable[dict], label: int, season_type: str, now: datetime,
                      job_id: Optional[int] = None,
                      identity_filter: Optional[Callable[[str], bool]] = None) -> dict:
    """player_advanced rows into analytics_values for linked players.

    Returns the counts plus `identity_requests`, a list of NBA.com player ids (most minutes first,
    at most MAX_IDENTITY_REQUESTS) that have no link but a plausible ESPN namesake. The caller
    decides how to queue them; `identity_filter(person_id)` returning False drops an id before
    the cap is applied, so players looked up recently do not use up the cap.
    """
    _int_season_type(season_type)
    counts: dict = {}
    keys = _PlayerKeys(db)
    ref = f"nba_stats:season:{label}:{season_type}:leaguedashplayerstats"
    unlinked: list = []
    for r in rows:
        if r.get("kind") != "player_advanced":
            continue
        key = keys.get(r["nba_player_id"])
        if key is not None and not key.startswith("espn:"):
            _bump(counts, "skipped_non_espn")  # linked, but to a canon: entity the readers cannot show
            continue
        if key is None:
            _bump(counts, "skipped_unlinked")
            if identity.plausible_candidates(db, r.get("name"), team_abbr_for(r.get("nba_team_id"))):
                unlinked.append(r)
            continue
        for metric, field in PLAYER_FIELDS:
            _put(db, counts, metric=metric, entity_type="player", entity_key=key, value=r.get(field),
                 sample=r.get("min"), label=label, season_type=season_type, ref=ref, now=now,
                 job_id=job_id)
    unlinked.sort(key=lambda r: (r.get("min") is None, -(r.get("min") or 0.0), r["nba_player_id"]))
    wanted = [r["nba_player_id"] for r in unlinked
              if identity_filter is None or identity_filter(r["nba_player_id"])]
    counts["identity_requests"] = wanted[:MAX_IDENTITY_REQUESTS]
    return counts


def write_onoff(db, rows: Iterable[dict], label: int, season_type: str, now: datetime,
                job_id: Optional[int] = None) -> dict:
    """onoff rows into onoff_on, onoff_off and onoff_diff (on - off) for linked players.

    The sample for all three is the player's on-court minutes. The difference needs both sides.
    Values are keyed per team stint (see onoff_period_key): a traded player has one series per team.
    A row whose team is not a plain NBA.com team id is skipped (`skipped_unknown_team`).
    """
    _int_season_type(season_type)
    counts: dict = {}
    keys = _PlayerKeys(db)
    ref = f"nba_stats:season:{label}:{season_type}:teamplayeronoffdetails"
    for r in rows:
        if r.get("kind") != "onoff":
            continue
        key = keys.writable(counts, r["nba_player_id"])
        if key is None:
            continue
        team_id = str(r.get("nba_team_id") or "")
        if not team_id.isdigit():
            _bump(counts, "skipped_unknown_team")
            continue
        period = onoff_period_key(label, season_type, team_id)
        on_net, off_net, on_min = r.get("on_net"), r.get("off_net"), r.get("on_min")
        diff = None if on_net is None or off_net is None else on_net - off_net
        for metric, value in (("onoff_on", on_net), ("onoff_off", off_net), ("onoff_diff", diff)):
            _put(db, counts, metric=metric, entity_type="player", entity_key=key, value=value,
                 sample=on_min, label=label, season_type=season_type, ref=ref, now=now, job_id=job_id,
                 period=period)
    return counts


# ------------------------------------------------------------------ typed table writers

def write_lineups(db, rows: Iterable[dict], label: int, season_type: str, now: datetime,
                  job_id: Optional[int] = None) -> dict:
    """Upsert lineup rows into nba_lineup_season by primary key. Lineups without minutes are skipped."""
    st = _int_season_type(season_type)
    counts: dict = {}
    batch: dict = {}
    for r in rows:
        if r.get("kind") != "lineup":
            continue
        if r.get("min") is None:
            _bump(counts, "skipped_no_minutes")
            continue
        pk = (r["nba_team_id"], r["group_id"])  # last one wins if a fetch repeats a group
        batch[pk] = {
            "season": label, "season_type": st, "nba_team_id": r["nba_team_id"], "group_id": r["group_id"],
            "player_ids": [str(p) for p in r.get("player_ids") or []], "group_name": r.get("group_name"),
            "minutes": r["min"], "gp": r.get("gp"), "poss": r.get("poss"),
            "off_rating": r.get("off_rating"), "def_rating": r.get("def_rating"),
            "net_rating": r.get("net_rating"), "fetched_at": now,
        }
    if batch:
        stmt = insert(NbaLineupSeason).values(list(batch.values()))
        stmt = stmt.on_conflict_do_update(
            constraint="pk_nba_lineup_season",
            set_={c: getattr(stmt.excluded, c) for c in (
                "player_ids", "group_name", "minutes", "gp", "poss", "off_rating", "def_rating",
                "net_rating", "fetched_at")})
        db.execute(stmt)
    counts["upserted"] = len(batch)
    return counts


def write_shots(db, rows: Iterable[dict], label: int, season_type: str, now: datetime,
                job_id: Optional[int] = None) -> dict:
    """Insert shots by natural key; a shot already stored is left alone (idempotent re-fetch)."""
    st = _int_season_type(season_type)
    counts: dict = {"inserted": 0}
    batch: dict = {}
    for r in rows:
        if r.get("kind") != "shot":
            continue
        pk = (r["game_id"], r["game_event_id"], r["nba_player_id"])
        batch[pk] = {
            "season": label, "season_type": st, "game_id": r["game_id"],
            "game_event_id": r["game_event_id"], "nba_player_id": r["nba_player_id"],
            "nba_team_id": r.get("nba_team_id"), "loc_x": r.get("loc_x"), "loc_y": r.get("loc_y"),
            "made": r.get("made"), "shot_type": r.get("shot_type"), "zone_basic": r.get("zone_basic"),
            "zone_area": r.get("zone_area"), "zone_range": r.get("zone_range"),
            "distance_ft": r.get("distance_ft"),
        }
    values = list(batch.values())
    for start in range(0, len(values), SHOT_CHUNK):
        chunk = values[start:start + SHOT_CHUNK]
        result = db.execute(insert(NbaShot).values(chunk).on_conflict_do_nothing(constraint="pk_nba_shot"))
        counts["inserted"] += max(int(result.rowcount or 0), 0)
    counts["seen"] = len(values)
    return counts


def write_league_zones(db, rows: Iterable[dict], label: int, season_type: str, now: datetime,
                       job_id: Optional[int] = None) -> dict:
    """Upsert league-wide zone totals (the baseline for zone comparisons)."""
    st = _int_season_type(season_type)
    counts: dict = {}
    batch: dict = {}
    for r in rows:
        if r.get("kind") != "shot_league_zone":
            continue
        if r.get("fga") is None or r.get("fgm") is None:
            _bump(counts, "skipped_no_attempts")
            continue
        batch[r["zone_basic"]] = {
            "season": label, "season_type": st, "zone_basic": r["zone_basic"], "fga": r["fga"],
            "fgm": r["fgm"], "fg_pct": r.get("fg_pct"), "fetched_at": now,
        }
    if batch:
        stmt = insert(NbaShotLeagueZone).values(list(batch.values()))
        stmt = stmt.on_conflict_do_update(
            constraint="pk_nba_shot_league_zone",
            set_={c: getattr(stmt.excluded, c) for c in ("fga", "fgm", "fg_pct", "fetched_at")})
        db.execute(stmt)
    counts["upserted"] = len(batch)
    return counts


# ------------------------------------------------------------------ identity

def apply_identity(db, rows: Iterable[dict], now: datetime) -> dict:
    """Link commonplayerinfo rows through identity.link_player (exact profile, never by name alone).

    `awaiting_bio` counts players left unlinked while a plausible ESPN namesake has no birth date
    stored yet: the ESPN bio backfill (plan 08) fills it and a later lookup can then link. The
    result merges into the job cursor, so every value is a number or a dict of numbers.
    """
    report = identity.IdentityReport()
    linked = awaiting_bio = looked_up = 0
    for r in rows:
        if r.get("kind") != "player_info":
            continue
        looked_up += 1
        key = identity.link_player(db, r["nba_player_id"], r.get("name"), r.get("birthdate"),
                                   r.get("position"), r.get("nba_team_id"), report, now)
        if key is not None:
            linked += 1
            continue
        candidates = identity.plausible_candidates(db, r.get("name"), team_abbr_for(r.get("nba_team_id")))
        if any(c.birth_date is None for c in candidates):
            awaiting_bio += 1
    return {"looked_up": looked_up, "linked": linked, "awaiting_bio": awaiting_bio,
            "identity": report.to_dict()}
