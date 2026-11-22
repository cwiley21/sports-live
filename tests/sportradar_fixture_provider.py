"""Offline Sportradar test helper: deterministic 30-team league served through httpx.MockTransport.

Lives under tests/ (never src/). install_sportradar_fixtures patches settings, the adapter's
upstream_client and the http layer's time indirections so nothing sleeps and no request leaves
the process. The key is only ever placed in settings; nothing here prints or logs it.
"""
from __future__ import annotations

import copy
import json
import re
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import httpx

from src.config.settings import settings
from src.providers.sportradar import adapter, http, teams

FIXTURES = Path(__file__).parent / "fixtures" / "sportradar"
_NS = uuid.UUID("6f1c2f1e-5b7a-4a52-9d52-0a1b2c3d4e5f")
REFERENCES = tuple(teams.NBA_TEAMS)  # reviewed table order = fixture team index


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def team_index(reference: str) -> int:
    return REFERENCES.index(str(reference))


def team_uuid(reference: str) -> str:
    return str(uuid.uuid5(_NS, f"team:{reference}"))


def fixture_player(reference: str, i: int) -> dict:
    t = team_index(reference)
    return {
        "uuid": str(uuid.uuid5(_NS, f"player:{reference}:{i}")),
        "full_name": f"Fixture Player T{t}-{i}",
        "birth_date": f"{1995 + i}-0{1 + i}-1{i}",
        "position": ("G", "G", "F", "C")[i],
        "primary_position": ("PG", "SG", "SF", "C")[i],
        "jersey_number": str(i + 1),
    }


def _team_header(reference: str) -> dict:
    team = teams.NBA_TEAMS[str(reference)]
    words = team.display_name.rsplit(" ", 1)
    return {"id": team_uuid(reference), "name": words[-1], "market": words[0] if len(words) > 1 else "",
            "alias": team.sr_alias, "reference": str(reference), "sr_id": f"sr:team:{reference}"}


def build_hierarchy(references=None) -> dict:
    refs = list(references) if references is not None else list(REFERENCES)
    divisions = []
    for start in range(0, len(refs), 5):
        divisions.append({"id": f"fixture-div-{start:04d}-0000-000000000000", "name": f"Division {start // 5}",
                          "alias": f"DIV{start // 5}", "teams": [_team_header(r) for r in refs[start:start + 5]]})
    half = (len(divisions) + 1) // 2
    conferences = [
        {"id": f"fixture-conf-{n:04d}-0000-000000000000", "name": f"Conference {n}", "alias": f"CONF{n}",
         "divisions": group}
        for n, group in enumerate((divisions[:half], divisions[half:])) if group
    ]
    return {"league": {"id": "fixture-league-0001-0000-000000000001", "name": "NBA", "alias": "NBA"},
            "conferences": conferences}


def build_profile(reference: str) -> dict:
    out = _team_header(reference)
    out["players"] = []
    for i in range(4):
        p = fixture_player(reference, i)
        out["players"].append({
            "id": p["uuid"], "reference": str(9_000_000 + team_index(reference) * 10 + i),
            "full_name": p["full_name"], "first_name": "Fixture", "last_name": f"T{team_index(reference)}-{i}",
            "jersey_number": p["jersey_number"], "position": p["position"],
            "primary_position": p["primary_position"], "status": "ACT", "birth_date": p["birth_date"],
        })
    return out


def _scale(node, factor: float):
    if isinstance(node, dict):
        return {k: _scale(v, factor) for k, v in node.items()}
    if isinstance(node, (int, float)) and not isinstance(node, bool):
        return round(node * factor, 4) if isinstance(node, float) else node
    return node


def build_statistics(reference: str, season: int = 2026) -> dict:
    t = team_index(reference)
    factor = 0.9 + 0.01 * t  # float stats vary by team index so ordering and averages are testable
    base = copy.deepcopy(_load("team_statistics_1.json"))
    out = {**_team_header(reference), "own_record": _scale(base["own_record"], factor),
           "opponents": _scale(base["opponents"], 2 - factor), "players": []}
    for i in range(4):
        template = copy.deepcopy(base["players"][min(i, len(base["players"]) - 1)])
        p = fixture_player(reference, i)
        template.update({"id": p["uuid"], "full_name": p["full_name"],
                         "reference": str(9_000_000 + t * 10 + i)})
        for part in ("total", "average"):
            template[part] = _scale(template.get(part) or {}, factor)
            if i == 2:
                template[part].pop("usage_pct", None)
        out["players"].append(template)
    return out


def build_schedule(date_str: str) -> dict:
    payload = copy.deepcopy(_load("daily_schedule.json"))
    payload["date"] = date_str
    for game in payload["games"]:
        game["scheduled"] = date_str + game["scheduled"][10:]
    return payload


_ROUTES = (
    (re.compile(r"league/hierarchy\.json$"), lambda m: build_hierarchy()),
    (re.compile(r"seasons/(\d{4})/([A-Z]{3})/teams/([^/]+)/statistics\.json$"),
     lambda m: build_statistics(_ref_of(m.group(3)), int(m.group(1)))),
    (re.compile(r"teams/([^/]+)/profile\.json$"), lambda m: build_profile(_ref_of(m.group(1)))),
    (re.compile(r"games/(\d{4})/(\d{2})/(\d{2})/schedule\.json$"),
     lambda m: build_schedule(f"{m.group(1)}-{m.group(2)}-{m.group(3)}")),
)


def _ref_of(uid: str) -> str:
    for ref in REFERENCES:
        if team_uuid(ref) == uid:
            return ref
    raise KeyError(uid)


def install_sportradar_fixtures(monkeypatch, *, key="FAKE-SECRET-0123456789abcdef", responses=None):
    """Patch settings, time and the adapter client; returns an object with `calls` and `restore()`."""
    calls: list = []
    overrides = dict(responses or {})
    clock = {"now": 1000.0}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        calls.append({"method": request.method, "path": path, "headers": dict(request.headers)})
        for needle, (status, body) in overrides.items():
            if needle in path:
                if isinstance(body, (dict, list)):
                    return httpx.Response(status, json=body)
                return httpx.Response(status, content=body if isinstance(body, bytes) else str(body).encode())
        for pattern, build in _ROUTES:
            m = pattern.search(path)
            if m:
                try:
                    return httpx.Response(200, json=build(m))
                except KeyError:
                    return httpx.Response(404, json={"message": "not found"})
        return httpx.Response(404, json={"message": "not found"})

    @asynccontextmanager
    async def fake_client(*, timeout=5.0, provider="sportradar"):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            yield client

    async def no_sleep(seconds):
        clock["now"] += seconds

    def fake_monotonic():
        clock["now"] += 0.001
        return clock["now"]

    monkeypatch.setattr(settings, "sportradar_enabled", True)
    monkeypatch.setattr(settings, "sportradar_api_key", key)
    monkeypatch.setattr(settings, "sportradar_base_url", "https://api.sportradar.com/nba")
    monkeypatch.setattr(settings, "sportradar_min_interval_seconds", 1.0)
    monkeypatch.setattr(http, "_monotonic", fake_monotonic)
    monkeypatch.setattr(http, "_sleep", no_sleep)
    monkeypatch.setattr(http, "_last", None)
    original = adapter.upstream_client
    monkeypatch.setattr(adapter, "upstream_client", fake_client)

    def restore():
        monkeypatch.setattr(adapter, "upstream_client", original)

    return SimpleNamespace(calls=calls, restore=restore, responses=overrides)
