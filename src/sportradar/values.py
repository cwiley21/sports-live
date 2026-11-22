"""Pure mapping from parsed Sportradar team statistics to analytics values (no session, no I/O).

Only metrics in the catalog are produced. A field that is absent or null yields no value (never 0);
a literal 0 is kept. Players without a usable internal key are skipped and counted.
"""
from __future__ import annotations

import math
from datetime import datetime
from typing import Optional

from src.analytics.metrics.nba_sportradar_catalog import CATALOG, CatalogEntry, period_key_for
from src.analytics.store import AnalyticsValueIn

SOURCE_KEY = "sportradar"
SPORT = "nba"


def _num(raw) -> Optional[float]:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    value = float(raw)
    return value if math.isfinite(value) else None


def _value(entry: CatalogEntry, block: dict) -> Optional[float]:
    total = block.get("total") or {}
    if entry.calc == "per_game":
        raw, games = _num(total.get(entry.field)), _num(total.get("games_played"))
        if raw is None or not games:
            return None
        return _num(raw / games)
    return _num((block.get(entry.section) or {}).get(entry.field))


def _sample(entry: CatalogEntry, block: dict, own: dict) -> Optional[int]:
    total = block.get("total") or {}
    n = _num(total.get(entry.sample_field))
    if n is None and entry.group == "opponent" and entry.sample_field == "games_played":
        n = _num((own.get("total") or {}).get("games_played"))
    return None if n is None or n < 0 else int(n)


def build_values(stats_row: dict, *, team_key: Optional[str], player_keys: dict, season_year: int,
                 season_type: str, job_id: Optional[int], now: datetime) -> tuple[list, int]:
    """Return (AnalyticsValueIn list, number of players skipped for lack of a usable link)."""
    period = period_key_for(season_year, season_type)
    ref = f"seasons/{season_year}/{season_type}/teams/{stats_row['team']['uuid']}/statistics"
    own = stats_row.get("own") or {}
    team_blocks = {"own": own, "opponent": stats_row.get("opponents") or {}}
    players = stats_row.get("players") or []
    skipped = sum(1 for p in players if p["uuid"] not in player_keys)

    targets = []  # (entity_type, entity_key, {group: block})
    if team_key is not None:
        targets.append(("team", team_key, team_blocks))
    for p in players:
        if p["uuid"] in player_keys:
            targets.append(("player", player_keys[p["uuid"]], {"player": p}))

    values = []
    for entity_type, entity_key, blocks in targets:
        for entry in CATALOG.values():
            block = blocks.get(entry.group)
            if entry.entity != entity_type or block is None:
                continue
            number = _value(entry, block)
            if number is None:
                continue
            number = _num(number * entry.scale)
            values.append(AnalyticsValueIn(
                metric_key=entry.key, source_key=SOURCE_KEY, sport=SPORT, entity_type=entity_type,
                entity_key=entity_key, scope="season", period_key=period, value_num=number,
                sample_size=_sample(entry, block, own), source_as_of=None, fetched_at=now,
                available_at=now, source_ref=ref, job_id=job_id))
    return values, skipped
