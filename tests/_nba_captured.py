"""Loaders for the real stats.nba.com fixtures captured in plan 14-09 (offline, no network).

The files live in tests/fixtures/stats_nba/captured/ (see NOTICE.md there). Each is a trimmed
live response: only `resource` and `resultSets`, every header kept, some row lists cut.
"""
import json
from pathlib import Path

CAPTURED = Path(__file__).parent / "fixtures" / "stats_nba" / "captured"


def load(name: str) -> dict:
    return json.loads((CAPTURED / name).read_text(encoding="utf-8"))


def result_set(name: str, set_name: str) -> list[dict]:
    """One result set of a captured file as a list of {header: value} dicts."""
    payload = load(name)
    for item in payload.get("resultSets") or [payload.get("resultSet")]:
        if item["name"] == set_name:
            return [dict(zip(item["headers"], row)) for row in item["rowSet"]]
    raise KeyError(set_name)


def miss_table(rows: list[tuple]) -> str:
    """Printable table of (entity, metric, ours, official, delta, tolerance) misses."""
    lines = [f"{'entity':<14}{'metric':<14}{'ours':>12}{'official':>12}{'delta':>10}{'tol':>8}"]
    for entity, metric, ours, official, delta, tol in rows:
        lines.append(f"{entity:<14}{metric:<14}{ours:>12.4f}{official:>12.4f}{delta:>10.4f}{tol:>8}")
    return "\n".join(lines)
