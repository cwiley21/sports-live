"""Read-only preview of stored Sportradar NBA metric values (D-06: restricted data, no internals)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.analytics.metrics import nba_sportradar
from src.analytics.metrics.nba_sportradar_catalog import CATALOG
from src.ingest.parse_util import fold_name
from src.models import AnalyticsValue, CanonicalEntity, Player
from src.providers.sportradar import teams

SOURCE = "sportradar"
MIN_ENTITIES_FOR_AVG = 5
_TYPE_LABELS = {"REG": "regular season", "PST": "playoffs", "PIT": "play-in",
                "IST": "in-season tournament", "PRE": "preseason"}


def utc_iso(value: Optional[datetime]) -> Optional[str]:
    """Stored timestamps are naive UTC; send them with a Z so browsers do not read local time."""
    if value is None:
        return None
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value.isoformat() + "Z"


def _split(period_key: str) -> tuple[int, str]:
    year, _, kind = period_key.partition(":")
    return int(year), kind or "REG"


def season_label(period_key: str) -> str:
    year, kind = _split(period_key)
    return f"{year}-{(year + 1) % 100:02d} {_TYPE_LABELS.get(kind, kind.lower())}"


def _base(entity_type: str):
    return select(AnalyticsValue).where(
        AnalyticsValue.source_key == SOURCE, AnalyticsValue.sport == "nba",
        AnalyticsValue.scope == "season", AnalyticsValue.entity_type == entity_type)


def _periods(db: Session) -> list[str]:
    stmt = select(AnalyticsValue.period_key).where(
        AnalyticsValue.source_key == SOURCE, AnalyticsValue.sport == "nba",
        AnalyticsValue.scope == "season").distinct()
    keys = [k for k in db.execute(stmt).scalars() if k and k.partition(":")[0].isdigit()]
    return sorted(keys, key=lambda k: (-_split(k)[0], _split(k)[1] != "REG", _split(k)[1]))


def _collapse(rows) -> dict[str, AnalyticsValue]:
    best: dict[str, AnalyticsValue] = {}
    for r in rows:
        cur = best.get(r.entity_key)
        if cur is None or (r.calc_version, r.version) > (cur.calc_version, cur.version):
            best[r.entity_key] = r
    return {k: v for k, v in best.items() if v.value_num is not None}


def _names(db: Session, entity_type: str, keys) -> dict[str, tuple[str, Optional[str]]]:
    out: dict[str, tuple[str, Optional[str]]] = {}
    espn = [k.split(":", 1)[1] for k in keys if k.startswith("espn:")]
    canon = [int(k.split(":", 1)[1]) for k in keys if k.startswith("canon:") and k.split(":", 1)[1].isdigit()]
    if entity_type == "team":
        for e in espn:
            try:
                out[f"espn:{e}"] = teams.team_display(e)
            except teams.UnknownTeamCode:
                pass
    else:
        for i in range(0, len(espn), 500):
            for p in db.execute(select(Player).where(Player.sport == "nba",
                                                     Player.espn_id.in_(espn[i:i + 500]))).scalars():
                out[f"espn:{p.espn_id}"] = (p.name or "", p.current_team_abbr)
    for i in range(0, len(canon), 500):
        for c in db.execute(select(CanonicalEntity).where(CanonicalEntity.id.in_(canon[i:i + 500]))).scalars():
            out[f"canon:{c.id}"] = (c.display_name or "", None)
    return out


def build_preview(db: Session, *, period_key: Optional[str] = None, entity_type: str = "team",
                  metric_key: Optional[str] = None, q: Optional[str] = None, limit: int = 50,
                  offset: int = 0, now: Optional[datetime] = None) -> dict:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is not None:
        now = now.astimezone(timezone.utc).replace(tzinfo=None)
    periods = _periods(db)
    options = [{"period_key": k, "label": season_label(k), "season_type": _split(k)[1]} for k in periods]
    metric_options = [{"metric_key": e.key, "label": e.label, "unit": e.unit, "sample_unit": e.sample_unit,
                       "entity_type": e.entity} for e in CATALOG.values()]
    period = period_key or (periods[0] if periods else None)

    def stored(metric: str) -> dict[str, AnalyticsValue]:
        if period is None:
            return {}
        return _collapse(db.execute(_base(entity_type).where(
            AnalyticsValue.metric_key == metric, AnalyticsValue.period_key == period)).scalars())

    metric = metric_key
    if metric is None:
        metric = next((e.key for e in CATALOG.values() if e.entity == entity_type and stored(e.key)), None)
    applied = {"period_key": period, "entity_type": entity_type, "metric_key": metric}
    entry = CATALOG.get(metric) if metric else None
    values = stored(metric) if entry is not None and entry.entity == entity_type else {}

    teams_stored = 0
    if period is not None:
        teams_stored = len(set(db.execute(select(AnalyticsValue.entity_key).where(
            AnalyticsValue.source_key == SOURCE, AnalyticsValue.sport == "nba",
            AnalyticsValue.scope == "season", AnalyticsValue.entity_type == "team",
            AnalyticsValue.period_key == period).distinct()).scalars()))
    # Small samples (e.g. a player with 1-2 games) must not lead the ranking or skew the average:
    # entities below the catalog's min_sample are listed after qualified ones, flagged, and left
    # out of the league average.
    min_sample = entry.min_sample if entry is not None else 0
    qualified = {k: v for k, v in values.items() if (v.sample_size or 0) >= min_sample}
    league_avg = None
    if len(qualified) >= MIN_ENTITIES_FOR_AVG and teams_stored == 30:
        league_avg = sum(v.value_num for v in qualified.values()) / len(qualified)

    names = _names(db, entity_type, list(values))
    needle = fold_name(q) if q and entity_type == "player" else ""
    stale_after = nba_sportradar.SPORTRADAR.stale_after_seconds
    rows = []
    for key, v in values.items():
        name, alias = names.get(key, (key, None))
        if needle and needle not in fold_name(name):
            continue
        rows.append({
            "entity_key": key, "entity_type": entity_type, "entity_name": name, "team_alias": alias,
            "metric_key": v.metric_key, "unit": entry.unit, "value": float(v.value_num),
            "league_avg": league_avg, "sample_size": v.sample_size, "sample_unit": entry.sample_unit,
            "period_key": v.period_key, "fetched_at": utc_iso(v.fetched_at),
            "calc_version": str(v.calc_version),
            "is_stale": (now - v.fetched_at).total_seconds() > stale_after, "teams_stored": teams_stored,
            "below_min_sample": key not in qualified, "min_sample": min_sample,
        })
    rows.sort(key=lambda r: (r["below_min_sample"], -r["value"], r["entity_name"]))
    return {"season_options": options, "metric_options": metric_options, "applied": applied,
            "rows": rows[offset:offset + limit], "total": len(rows)}
