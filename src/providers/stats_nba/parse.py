"""stats.nba.com result-set parser: pure, no network, no database.

The upstream shape is {"resultSets": [{"name", "headers", "rowSet"}]} (a few endpoints send a
single "resultSet" dict). Required headers are checked up front so a renamed or dropped column
fails the job loudly (ValueError) instead of writing wrong values. Messages name the set and
header only (our own constants), never row values.
"""
from __future__ import annotations

from typing import Any


def _sets(payload: Any) -> list:
    if not isinstance(payload, dict):
        raise ValueError("stats.nba.com payload is not an object")
    many = payload.get("resultSets")
    if isinstance(many, list):
        return many
    one = payload.get("resultSet")
    if isinstance(one, dict):
        return [one]
    if isinstance(one, list):
        return one
    raise ValueError("stats.nba.com payload has no resultSets")


def result_sets_to_rows(payload: dict, required: dict[str, set[str]]) -> dict[str, list[dict]]:
    """Return {set name: [row dict]} for each set named in `required`.

    A missing set, a missing required header or a row whose length does not match its headers
    raises ValueError. An empty rowSet gives an empty list. Sets not named in `required` are
    ignored.
    """
    by_name: dict[str, dict] = {}
    for item in _sets(payload):
        if isinstance(item, dict) and isinstance(item.get("name"), str):
            by_name.setdefault(item["name"], item)
    out: dict[str, list[dict]] = {}
    for name in sorted(required):
        item = by_name.get(name)
        if item is None:
            raise ValueError(f"stats.nba.com schema drift: set {name} missing")
        headers = item.get("headers")
        rows = item.get("rowSet")
        if not isinstance(headers, list) or not all(isinstance(h, str) for h in headers):
            raise ValueError(f"stats.nba.com schema drift: set {name} has no headers")
        for header in sorted(required[name]):
            if header not in headers:
                raise ValueError(f"stats.nba.com schema drift: set {name} missing header {header}")
        if not isinstance(rows, list):
            raise ValueError(f"stats.nba.com schema drift: set {name} has no rowSet")
        parsed = []
        for row in rows:
            if not isinstance(row, list) or len(row) != len(headers):
                raise ValueError(f"stats.nba.com schema drift: set {name} has a malformed row")
            parsed.append(dict(zip(headers, row)))
        out[name] = parsed
    return out
