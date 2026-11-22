import copy
import json
from pathlib import Path

import httpx
import pytest

import src.data.mlb as mlb
from src.core.resilience import CircuitBreaker, FreshOrStaleCache

FIX = Path(__file__).parent / "fixtures" / "mlb"


def load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


class _Resp:
    def __init__(self, data):
        self._d = data

    def raise_for_status(self):
        return None

    def json(self):
        return self._d


class _Client:
    def __init__(self, results):
        self._r = results

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, *a, **k):
        item = self._r.pop(0) if len(self._r) > 1 else self._r[0]
        if isinstance(item, Exception):
            raise item
        return _Resp(copy.deepcopy(item))


def serve(monkeypatch, *results):
    monkeypatch.setattr(mlb.httpx, "AsyncClient", lambda **kw: _Client(list(results)))


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    monkeypatch.setattr(mlb, "espn_circuit_breaker", CircuitBreaker("espn_test", 50, 60))
    for name in ("_scoreboard_cache", "_live_summary_cache", "_pregame_summary_cache"):
        monkeypatch.setattr(mlb, name, FreshOrStaleCache(ttl_seconds=60))


def _fresh_summary_caches(monkeypatch):
    for name in ("_live_summary_cache", "_pregame_summary_cache"):
        monkeypatch.setattr(mlb, name, FreshOrStaleCache(ttl_seconds=60))


def test_club_ids_match_teams_list():
    teams = load("teams_list.json")
    ids = set()

    def walk(o):
        if isinstance(o, dict):
            if "abbreviation" in o and "id" in o and "displayName" in o:
                ids.add(str(o["id"]))
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(teams)
    assert ids == set(mlb.MLB_CLUB_TEAM_IDS)


async def test_scoreboard_day(monkeypatch):
    serve(monkeypatch, load("scoreboard_day.json"))
    r = await mlb.get_scoreboard()
    assert r["week"] is None and r["is_stale"] is False
    assert len(r["games"]) == 6
    for g in r["games"]:
        assert isinstance(g["id"], str)
        assert g["seasonType"] is not None
        assert g["startTime"]
        assert g["situation"] is None
        assert g["isClubGame"] is True
    assert r["games"][0]["wasSuspended"] is True  # competition.wasSuspended per README
    assert r["games"][0]["status"]["period"] >= 9


async def test_scoreboard_doubleheader(monkeypatch):
    serve(monkeypatch, load("scoreboard_doubleheader.json"))
    games = (await mlb.get_scoreboard())["games"]
    assert len(games) == 2
    assert games[0]["id"] != games[1]["id"]
    assert games[0]["homeTeam"]["id"] == games[1]["homeTeam"]["id"]
    assert games[0]["startTime"] != games[1]["startTime"]


async def test_scoreboard_all_star_not_club_game(monkeypatch):
    data = load("scoreboard_day.json")
    comps = data["events"][0]["competitions"][0]["competitors"]
    comps[0]["team"]["id"] = "32"
    comps[1]["team"]["id"] = "31"
    serve(monkeypatch, data)
    games = (await mlb.get_scoreboard())["games"]
    assert games[0]["isClubGame"] is False
    assert games[1]["isClubGame"] is True


async def test_summary_regular_final(monkeypatch):
    d = load("summary_final_regular.json")
    serve(monkeypatch, d)
    s = await mlb.get_game_summary("401816943")
    assert s["status"]["state"] == "post"
    assert s["statusName"] == "STATUS_FINAL"
    assert s["seasonType"] == 2
    assert s["startTime"] == d["header"]["competitions"][0]["date"]
    assert s["situation"] is None
    assert s["wasSuspended"] is False
    assert s["isClubGame"] is True
    assert max(len(s["homeTeam"]["linescores"]), len(s["awayTeam"]["linescores"])) == 9
    assert s["status"]["period"] == 9
    assert isinstance(s["homeTeam"]["score"], int)


async def test_summary_extras(monkeypatch):
    serve(monkeypatch, load("summary_final_extras.json"))
    s = await mlb.get_game_summary("401694912")
    assert max(len(s["homeTeam"]["linescores"]), len(s["awayTeam"]["linescores"])) > 9
    assert s["status"]["period"] > 9


@pytest.mark.parametrize("fx,stype", [("summary_final_spring.json", 1), ("summary_final_postseason.json", 3)])
async def test_summary_season_type(monkeypatch, fx, stype):
    serve(monkeypatch, load(fx))
    assert (await mlb.get_game_summary("x"))["seasonType"] == stype


async def test_summary_all_star_not_club(monkeypatch):
    d = load("summary_final_regular.json")
    for c in d["header"]["competitions"][0]["competitors"]:
        c["team"]["id"] = "32" if c["homeAway"] == "home" else "31"
    serve(monkeypatch, d)
    assert (await mlb.get_game_summary("x"))["isClubGame"] is False


async def test_summary_suspended_by_status_text(monkeypatch):
    d = load("summary_suspended.json")
    serve(monkeypatch, d)
    s = await mlb.get_game_summary("401695613")
    assert s["wasSuspended"] is True
    assert s["statusName"] == d["header"]["competitions"][0]["status"]["type"]["name"]


async def test_summary_suspended_by_field(monkeypatch):
    d = load("summary_suspended.json")
    comp = d["header"]["competitions"][0]
    comp["wasSuspended"] = True
    comp["status"]["type"].update(
        {"name": "STATUS_FINAL", "detail": "Final", "description": "Final", "shortDetail": "Final"}
    )
    serve(monkeypatch, d)
    assert (await mlb.get_game_summary("401695613"))["wasSuspended"] is True


async def test_summary_postponed(monkeypatch):
    serve(monkeypatch, load("summary_postponed.json"))
    s = await mlb.get_game_summary("p")
    assert s["statusName"] == "STATUS_POSTPONED"
    assert s["statusName"] != "STATUS_FINAL"
    assert s["wasSuspended"] is False


async def test_summary_tied(monkeypatch):
    serve(monkeypatch, load("summary_tied.json"))
    t = await mlb.get_game_summary("t")
    assert t["homeTeam"]["score"] == t["awayTeam"]["score"]


async def test_summary_pre_and_in_progress(monkeypatch):
    serve(monkeypatch, load("summary_pre.json"))
    s = await mlb.get_game_summary("a")
    assert s["status"]["state"] == "pre" and s["leadersLabel"] == "Season"
    _fresh_summary_caches(monkeypatch)
    serve(monkeypatch, load("summary_in_progress.json"))
    s = await mlb.get_game_summary("b")
    assert s["status"]["state"] == "in" and s["status"]["period"] == 5


async def test_boxscore_batting_and_pitching(monkeypatch):
    serve(monkeypatch, load("summary_final_regular.json"))
    b = await mlb.get_boxscore("g")
    assert b["homeTeam"]["team"] and b["awayTeam"]["team"]
    for t in (b["homeTeam"], b["awayTeam"]):
        assert [c["name"] for c in t["categories"]] == ["batting", "pitching"]
        assert [c["title"] for c in t["categories"]] == ["Batting", "Pitching"]
        assert t["categories"][0]["athletes"][0]["stats"]["AB"] is not None


async def test_plays_pagination(monkeypatch):
    serve(monkeypatch, load("summary_final_regular.json"))
    r = await mlb.get_plays("g", limit=5, offset=2)
    assert r["total"] == 15 and len(r["plays"]) == 5 and r["offset"] == 2
    assert r["plays"][0]["period"] == 1 and r["plays"][0]["clock"] == "1st Inning"


async def test_roster_grouped_and_flat(monkeypatch):
    serve(monkeypatch, load("roster_team.json"))
    grouped = await mlb.get_team_roster("19")
    assert len(grouped) > 20 and grouped[0]["id"]
    serve(monkeypatch, {"athletes": [{"id": "1", "displayName": "A", "position": {"abbreviation": "P"}}]})
    flat = await mlb.get_team_roster("19")
    assert flat == [{"id": "1", "name": "A", "position": "P", "headshot": None}]


async def test_require_fresh_raises_and_default_serves_stale(monkeypatch):
    serve(monkeypatch, load("summary_final_regular.json"))
    ok = await mlb.get_game_summary("g")
    assert ok["is_stale"] is False
    mlb._pregame_summary_cache._fresh.clear()
    mlb._live_summary_cache._fresh.clear()
    serve(monkeypatch, httpx.ConnectError("down"))
    with pytest.raises(Exception):
        await mlb.get_game_summary("g", require_fresh=True)
    stale = await mlb.get_game_summary("g")
    assert stale["is_stale"] is True


async def test_malformed_payload_raises_without_cache(monkeypatch):
    serve(monkeypatch, {"header": "garbage"})
    with pytest.raises(Exception):
        await mlb.get_game_summary("bad")
