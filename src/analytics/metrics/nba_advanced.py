"""The one owner of every shared NBA metric definition and its source-binding list.

Learner note: the registry is the single list of what a metric means and where it may come from.
The UI popovers and the source order read from it, so a wrong binding shows up as a missing
number far from the cause.

Why one function owns everything: ensure_loaded() imports the modules in this package in
alphabetical order, and each module's register() skips a key that already exists. If two modules
registered the same key with different bindings, whichever loaded first would silently win and the
other's bindings would be lost (Phase 14 Pitfall 1). Here nba_sportradar.register() delegates to
register_nba_metrics(), so the result is identical whichever module runs first, and a key that
already exists with DIFFERENT bindings raises instead of being skipped.

Percent values are fractions 0-1 everywhere (matches the Sportradar catalog). No key may start with
a source name plus an underscore (the registry rejects "nba_stats_..." and "derived_...").
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from src.analytics import registry
from src.analytics.metrics.nba_sportradar_catalog import CATALOG
from src.nba_analytics.derive import CALC_VERSION as DERIVED_CALC_VERSION

# One set of binding objects: nba_sportradar re-exports SPORTRADAR and DERIVED from here (this module
# never imports nba_sportradar, so there is no import cycle).
SPORTRADAR = registry.SourceBinding("sportradar", stale_after_seconds=10 * 86400, freshness_job_type="sportradar_check")
NBA_STATS = registry.SourceBinding("nba_stats", stale_after_seconds=10 * 86400, freshness_job_type="nba_stats_check")
DERIVED = registry.SourceBinding("derived", stale_after_seconds=4 * 86400)

# Registry version of the metric definitions. It is NOT the derived-formula version: derived values
# carry derive.CALC_VERSION (DERIVED_CALC_VERSION), and the definition text below says which one.
# Raising this would also move every nba_stats value to a new calc_version series, so it stays 1.
CALC_VERSION = 1
SPORTS = ("nba",)

# Catalog keys that Phase 14 can also fill from stats.nba.com: order is Sportradar, nba_stats, derived (D-03).
SHARED_WITH_NBA_STATS = frozenset({
    "ts_pct", "efg_pct", "usage_pct", "team_off_rating", "team_def_rating", "team_net_rating",
    "team_efg_pct", "team_opp_efg_pct", "team_ts_pct",
})
# Catalog keys that gain a derived fallback although the catalog does not mark them derived.
SPORTRADAR_PLUS_DERIVED = frozenset({"team_possessions_pg"})


@dataclass(frozen=True)
class NbaMetric:
    key: str
    label: str
    unit: str
    entities: tuple[str, ...]
    definition: str
    sources: tuple[registry.SourceBinding, ...]
    min_sample: Optional[int] = None


def _has_derived(sources: tuple[registry.SourceBinding, ...]) -> bool:
    return any(b.source_key == "derived" for b in sources)


def _catalog_bindings(key: str, derived: bool) -> tuple[registry.SourceBinding, ...]:
    if key in SHARED_WITH_NBA_STATS:
        return (SPORTRADAR, NBA_STATS, DERIVED)
    if key in SPORTRADAR_PLUS_DERIVED or derived:
        return (SPORTRADAR, DERIVED)
    return (SPORTRADAR,)


def _with_calc(text: str) -> str:
    """A metric that can be derived ends its definition with the calc version."""
    return f"{text.rstrip('. ')}, calc v{DERIVED_CALC_VERSION}"


_ZONES = (
    ("zone_fg_restricted_area", "Restricted area"),
    ("zone_fg_paint_non_ra", "Paint (non-restricted area)"),
    ("zone_fg_mid_range", "Mid-range"),
    ("zone_fg_left_corner_3", "Left corner 3"),
    ("zone_fg_right_corner_3", "Right corner 3"),
    ("zone_fg_above_break_3", "Above the break 3"),
    ("zone_fg_backcourt", "Backcourt"),
)

_NBA_STATS_ONLY = (NBA_STATS,)
_NBA_STATS_DERIVED = (NBA_STATS, DERIVED)

_TOV_FORMULA = "Turnovers divided by (FGA + 0.44 x FTA + turnovers)"
_TEAM_TOV_FORMULA = "Total turnovers (team turnovers included) divided by possessions"

# Phase 14-only keys (the Sportradar catalog has none of them).
_PHASE14: tuple[NbaMetric, ...] = (
    NbaMetric("ast_rate", "Assist rate", "pct", ("player",),
              _with_calc("Share of teammate field goals the player assisted while on the floor: "
                         "assists divided by (minutes played / (team minutes / 5) x team FGM - player FGM)"),
              _NBA_STATS_DERIVED, 500),
    NbaMetric("tov_rate", "Turnover rate", "pct", ("player",),
              _with_calc(f"{_TOV_FORMULA} for the player; lower is better"),
              _NBA_STATS_DERIVED, 500),
    NbaMetric("pace", "Pace", "pace", ("team",),
              _with_calc("Possessions per 48 minutes: 48 x game possessions / (team minutes / 5)"),
              _NBA_STATS_DERIVED),
    NbaMetric("team_tov_rate", "Team turnover rate", "pct", ("team",),
              _with_calc(f"{_TEAM_TOV_FORMULA}; lower is better"),
              _NBA_STATS_DERIVED),
    NbaMetric("team_opp_tov_rate", "Opponent turnover rate forced", "pct", ("team",),
              _with_calc(f"{_TEAM_TOV_FORMULA} for opponents of this team; higher means more turnovers forced"),
              _NBA_STATS_DERIVED),
    NbaMetric("onoff_on", "Net rating with the player on the floor", "rating", ("player",),
              "Team net rating (points scored minus points allowed per 100 possessions) while the player is on the floor.",
              _NBA_STATS_ONLY, 500),
    NbaMetric("onoff_off", "Net rating with the player off the floor", "rating", ("player",),
              "Team net rating (points scored minus points allowed per 100 possessions) while the player is off the floor.",
              _NBA_STATS_ONLY, 500),
    NbaMetric("onoff_diff", "On/off net rating difference", "rating", ("player",),
              "Net rating with the player on the floor minus net rating with the player off the floor.",
              _NBA_STATS_ONLY, 500),
    NbaMetric("lineup_net", "Lineup net rating", "rating", ("team", "player"),
              "Net rating (points scored minus points allowed per 100 possessions) of a five-man lineup over the minutes it shared the floor.",
              _NBA_STATS_ONLY, 20),
) + tuple(
    NbaMetric(key, f"{zone} FG %", "pct", ("team", "player"),
              f"Field goals made divided by attempted in the {zone.lower()} zone.",
              _NBA_STATS_ONLY, 50)
    for key, zone in _ZONES
)


def all_nba_metrics() -> list[NbaMetric]:
    """Every shared NBA metric: the Sportradar catalog plus the Phase 14-only keys."""
    metrics: list[NbaMetric] = []
    for key, entry in CATALOG.items():
        sources = _catalog_bindings(key, entry.derived)
        text = _with_calc(entry.definition) if _has_derived(sources) else entry.definition
        metrics.append(NbaMetric(key, entry.label, entry.unit, (entry.entity,), text, sources, entry.min_sample))
    metrics.extend(_PHASE14)
    return metrics


def register_nba_metrics() -> None:
    """Register every NBA metric. Same-binding keys are skipped; different bindings raise (never silent)."""
    existing = {m.key: m for m in registry.all_metrics()}
    for metric in all_nba_metrics():
        current = existing.get(metric.key)
        if current is not None:
            if current.sources != metric.sources:
                raise ValueError(
                    f"{metric.key}: already registered with sources "
                    f"{[b.source_key for b in current.sources]}, expected {[b.source_key for b in metric.sources]}"
                )
            continue
        registry.register_metric(
            registry.MetricDefinition(
                key=metric.key,
                label=metric.label,
                unit=metric.unit,
                scope="season",
                entity_types=metric.entities,
                sports=SPORTS,
                sources=metric.sources,
                calc_version=CALC_VERSION,
                definition_text=metric.definition,
                min_sample=metric.min_sample,
            )
        )


def register() -> None:
    """Called by registry.ensure_loaded()."""
    register_nba_metrics()
