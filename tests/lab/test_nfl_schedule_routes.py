"""Public schedule routes behind the Analytics page's season + week selector (read-only, DB only)."""
from datetime import datetime, timezone

import pytest
from sqlalchemy import func, select

from src.api import nfl_schedule
from src.models import NflverseGame

WEEKS, GAMES, LOOKUP = "/analytics/nfl/weeks", "/analytics/nfl/games", "/analytics/nfl/games/lookup"
GAME_KEYS = {"game_id", "espn_id", "home", "away", "kickoff_utc", "gameday", "kickoff_precision",
             "home_score", "away_score", "status"}


def _g(game_id, season, season_type, week, day, home="AAA", away="BBB", *, espn=None, scores=None, kickoff=None):
    return NflverseGame(
        game_id=game_id, season=season, season_type=season_type, week=week,
        gameday=datetime.fromisoformat(day), home_team=home, away_team=away, espn=espn,
        home_score=None if scores is None else scores[0], away_score=None if scores is None else scores[1],
        kickoff_utc=kickoff)


def _seed(db):
    db.add_all([
        _g("2024_01_A", 2024, "REG", 1, "2024-09-05", "KC", "BAL", espn="401", scores=(27, 20),
           kickoff=datetime(2024, 9, 6, 0, 20, tzinfo=timezone.utc)),
        _g("2024_01_B", 2024, "REG", 1, "2024-09-08", "LA", "WAS", espn="402", scores=(14, 17)),
        _g("2024_01_C", 2024, "REG", 1, "2024-09-08", "CHI", "DET", espn=None),
        _g("2024_02_A", 2024, "REG", 2, "2024-09-15", "NE", "SEA", espn="404"),
        _g("2024_19_A", 2024, "POST", 19, "2025-01-11", "PIT", "BAL", espn="501", scores=(14, 28)),
        _g("2024_20_A", 2024, "POST", 20, "2025-01-18", "KC", "HOU", espn="502", scores=(23, 14)),
        _g("2024_21_A", 2024, "POST", 21, "2025-01-26", "KC", "BUF", espn="503", scores=(32, 29)),
        _g("2024_22_A", 2024, "POST", 22, "2025-02-09", "KC", "PHI", espn="504", scores=(22, 40)),
        _g("2025_01_A", 2025, "REG", 1, "2025-09-04", "DAL", "PHI", espn="601"),
    ])
    db.commit()


@pytest.fixture
def env(lab_db, lab_client):
    _seed(lab_db)
    return lab_db, lab_client


def _pin_now(monkeypatch, iso):
    monkeypatch.setattr(nfl_schedule, "_utc_now", lambda: datetime.fromisoformat(iso).replace(tzinfo=timezone.utc))


def test_weeks_lists_seasons_newest_first_with_labels_and_counts(env, monkeypatch):
    _, client = env
    _pin_now(monkeypatch, "2024-09-08T12:00:00")
    r = client.get(WEEKS)                                    # anonymous: no auth header
    assert r.status_code == 200
    body = r.json()
    assert [s["season"] for s in body["seasons"]] == [2025, 2024]
    s2024 = {w["week"]: w for w in body["seasons"][1]["weeks"]}
    assert s2024[1]["label"] == "Week 1" and s2024[1]["n_games"] == 3 and s2024[1]["season_type"] == "REG"
    assert [s2024[w]["label"] for w in (19, 20, 21, 22)] == ["Wild Card", "Divisional", "Conference", "Super Bowl"]
    assert s2024[22]["season_type"] == "POST"


def test_public_cache_headers_match_the_models_route(env, monkeypatch):
    _, client = env
    _pin_now(monkeypatch, "2024-09-08T12:00:00")
    for url in (WEEKS, f"{GAMES}?season=2024&week=1", f"{LOOKUP}?espn_id=401"):
        r = client.get(url)
        assert r.status_code == 200
        assert r.headers["cache-control"] == "public, max-age=60"
        assert r.headers["vary"].startswith("Authorization, Cookie")   # CORS middleware may append Origin


@pytest.mark.parametrize("now, expected", [
    ("2024-09-08T12:00:00", (2024, 1)),   # Sunday: week 1 still has a game today
    ("2024-09-09T23:00:00", (2024, 1)),   # Monday night is still week 1 (a game day counts until the day after)
    ("2024-09-11T01:00:00", (2024, 2)),   # Wednesday: the week has turned over
    ("2030-06-01T00:00:00", (2025, 1)),   # nothing left on the schedule: the latest game's week
])
def test_current_week_is_the_week_of_the_next_game(env, monkeypatch, now, expected):
    _, client = env
    _pin_now(monkeypatch, now)
    cur = client.get(WEEKS).json()["current"]
    assert (cur["season"], cur["week"]) == expected


def test_empty_schedule_has_no_current_and_no_seasons(lab_client):
    r = lab_client.get(WEEKS)
    assert r.status_code == 200 and r.json() == {"current": None, "seasons": []}


def test_week_games_fixed_fields_sort_status_and_precision(env):
    _, client = env
    body = client.get(f"{GAMES}?season=2024&week=1").json()
    assert (body["season"], body["week"], body["season_type"], body["label"]) == (2024, 1, "REG", "Week 1")
    games = body["games"]
    assert [g["game_id"] for g in games] == ["2024_01_A", "2024_01_B", "2024_01_C"]
    assert all(set(g) == GAME_KEYS for g in games)
    a, b, c = games
    assert a["kickoff_precision"] == "time" and a["kickoff_utc"].startswith("2024-09-06T00:20")
    assert a["gameday"] == "2024-09-05"
    assert b["kickoff_utc"] is None and b["kickoff_precision"] == "date" and b["gameday"] == "2024-09-08"
    assert (a["status"], a["home_score"], a["away_score"]) == ("final", 27, 20)
    assert (c["status"], c["home_score"], c["away_score"]) == ("scheduled", None, None)
    assert c["espn_id"] is None and a["espn_id"] == "401"                 # unlinked games are still listed
    assert (b["home"], b["away"]) == ("LAR", "WSH")                       # nflverse codes shown as ESPN display codes


def test_postseason_week_carries_its_round_label(env):
    _, client = env
    body = client.get(f"{GAMES}?season=2024&week=22").json()
    assert body["season_type"] == "POST" and body["label"] == "Super Bowl" and len(body["games"]) == 1


def test_unknown_week_is_an_empty_200_and_bad_ranges_are_422(env):
    _, client = env
    r = client.get(f"{GAMES}?season=2024&week=9")
    assert r.status_code == 200 and r.json()["games"] == [] and r.json()["label"] is None
    for qs in ("season=1900&week=1", "season=2200&week=1", "season=2024&week=0", "season=2024&week=99",
               "season=2024", "week=1", "season=abc&week=1"):
        assert client.get(f"{GAMES}?{qs}").status_code == 422, qs


def test_lookup_resolves_season_and_week_and_404s_unknown(env):
    _, client = env
    assert client.get(f"{LOOKUP}?espn_id=503").json() == {"game_id": "2024_21_A", "season": 2024, "week": 21}
    assert client.get(f"{LOOKUP}?espn_id=nope").status_code == 404
    assert client.get(f"{LOOKUP}?espn_id=bad%20id").status_code == 422
    assert client.get(LOOKUP).status_code == 422


def test_routes_are_read_only(env, monkeypatch):
    db, client = env
    _pin_now(monkeypatch, "2024-09-08T12:00:00")
    before = db.execute(select(func.count()).select_from(NflverseGame)).scalar_one()
    for url in (WEEKS, f"{GAMES}?season=2024&week=1", f"{LOOKUP}?espn_id=401"):
        client.get(url)
    db.rollback()
    assert db.execute(select(func.count()).select_from(NflverseGame)).scalar_one() == before
    assert client.post(WEEKS).status_code == 405


@pytest.fixture
def espn_poisoned(monkeypatch):
    """Replace every ESPN/httpx egress point with a recorder (an AssertionError could be swallowed by a
    broad except, so the tests assert on the recorded `calls` list instead)."""
    import httpx
    from src.providers.espn import transport

    calls = []

    async def _async_rec(*a, **k):
        calls.append(("async", a, k))
        raise RuntimeError("ESPN forbidden")

    def _sync_rec(*a, **k):
        calls.append(("sync", a, k))
        raise RuntimeError("ESPN forbidden")

    monkeypatch.setattr(transport, "get_json", _async_rec)
    monkeypatch.setattr(transport, "upstream_client", _sync_rec)
    real_sync_send = httpx.Client.send
    real_async_send = httpx.AsyncClient.send

    def _sync_send(self, request, *a, **k):          # the in-process TestClient itself goes through send
        if request.url.host == "testserver":
            return real_sync_send(self, request, *a, **k)
        return _sync_rec(request)

    async def _async_send(self, request, *a, **k):
        if request.url.host == "testserver":
            return await real_async_send(self, request, *a, **k)
        return await _async_rec(request)

    monkeypatch.setattr(httpx.AsyncClient, "send", _async_send)
    monkeypatch.setattr(httpx.Client, "send", _sync_send)
    return calls


def test_schedule_routes_never_call_espn(env, monkeypatch, espn_poisoned):
    _, client = env
    _pin_now(monkeypatch, "2024-09-08T12:00:00")
    assert client.get(WEEKS).status_code == 200
    r = client.get(f"{GAMES}?season=2024&week=1")
    assert r.status_code == 200
    a = r.json()["games"][0]
    assert (a["status"], a["home_score"], a["away_score"]) == ("final", 27, 20)
    assert client.get(f"{LOOKUP}?espn_id=401").status_code == 200
    assert espn_poisoned == []


def test_schedule_module_has_no_espn_imports():
    import ast
    tree = ast.parse(open(nfl_schedule.__file__, encoding="utf-8").read())
    mods = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods += [a.name for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            mods.append(n.module or "")
    bad = [m for m in mods if any(w in m.lower() for w in ("espn", "httpx", "providers"))]
    assert bad == []
