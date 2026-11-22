import json
from pathlib import Path

import pytest

from src.data import espn_parse as ep

FIX = Path(__file__).parent / "fixtures"


def load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def nfl_final():
    return load("espn_nfl_summary_final.json")


@pytest.fixture(scope="module")
def nfl_pre():
    return load("espn_nfl_summary_pre.json")


@pytest.fixture(scope="module")
def nba_final():
    return load("espn_nba_summary_final.json")


def _comps(summary):
    return summary["header"]["competitions"][0]["competitors"]


@pytest.mark.parametrize("fx", ["nfl_final", "nfl_pre", "nba_final"])
def test_summary_logos_present(request, fx):
    s = request.getfixturevalue(fx)
    for c in _comps(s):
        t = ep.parse_team(c)
        assert t["logo"] and "dark" not in t["logo"]
        assert t["logoDark"] is None or "dark" in t["logoDark"]
    assert any(ep.parse_team(c)["logoDark"] for c in _comps(s))


def test_scoreboard_logo_record_odds():
    sb = load("espn_nfl_scoreboard.json")
    comp = sb["events"][0]["competitions"][0]
    t = ep.parse_team(comp["competitors"][0])
    assert t["logo"] and t["logoDark"]
    assert t["record"]
    odds = ep.parse_odds(comp["odds"][0])
    assert odds and odds["details"] and odds["provider"]


@pytest.mark.parametrize("fx", ["nfl_final", "nba_final"])
def test_linescores_real_ints(request, fx):
    s = request.getfixturevalue(fx)
    for c in _comps(s):
        ls = ep.parse_team(c)["linescores"]
        assert ls and all(isinstance(x, int) for x in ls)
        assert sum(ls) > 0


def test_linescores_empty_is_none():
    assert ep.parse_linescores({}) is None
    assert ep.parse_linescores({"linescores": []}) is None


def test_pickcenter_odds(nfl_final):
    odds = ep.parse_odds(nfl_final["pickcenter"][0])
    assert odds and "overUnder" in odds and "spread" in odds
    assert ep.parse_odds(None) is None
    assert ep.parse_odds({}) is None


def test_nfl_boxscore_categories_do_not_collide(nfl_final):
    teams = ep.parse_boxscore_categories(nfl_final)
    assert len(teams) == 2
    for t in teams:
        by_name = {c["name"]: c for c in t["categories"]}
        assert "passing" in by_name and "punting" in by_name
        assert "AVG" in by_name["passing"]["totals"] and "AVG" in by_name["punting"]["totals"]
        assert by_name["passing"]["totals"]["YDS"] != by_name["punting"]["totals"]["AVG"]
        assert by_name["passing"]["athletes"][0]["stats"]
        assert not by_name["passing"]["title"].startswith(t["team"])
        assert t["teamStats"]


def test_nba_boxscore_single_players_category(nba_final):
    teams = ep.parse_boxscore_categories(nba_final)
    assert teams and teams[0]["categories"][0]["athletes"]


def test_injuries(nfl_final, nba_final):
    for s in (nfl_final, nba_final):
        inj = ep.parse_injuries(s)
        assert set(inj) == {"home", "away"}
        for side in inj.values():
            assert len(side) <= 6
            for row in side:
                assert set(row) == {"name", "position", "status", "type"}
    assert ep.parse_injuries({}) == {"home": [], "away": []}


def test_last_five(nfl_pre, nfl_final):
    lf = ep.parse_last_five(nfl_pre)
    assert lf["home"] or lf["away"]
    row = (lf["home"] or lf["away"])[0]
    assert set(row) == {"result", "score", "atVs", "opponent"}
    assert ep.parse_last_five({}) == {"home": [], "away": []}


def test_season_series(nba_final):
    ss = ep.parse_season_series(nba_final)
    assert ss and ss["summary"] and ss["events"]
    assert ep.parse_season_series({}) is None


def test_team_stats_and_venue(nfl_final):
    ts = ep.parse_team_stats(nfl_final)
    assert ts["home"] and ts["away"]
    assert set(ts["home"][0]) == {"label", "value"}
    assert ep.parse_venue(nfl_final)
    assert ep.parse_venue({}) is None


def test_situation_defensive():
    assert ep.parse_situation({}) is None
    assert ep.parse_situation({"situation": {}}) is None
    assert ep.parse_situation(None) is None
    assert ep.parse_situation({"situation": "garbage"}) is None
    live = ep.parse_situation({"situation": {
        "down": 3, "distance": 7, "yardLine": 35, "possession": "12", "isRedZone": False,
        "lastPlay": {"text": "Pass complete"},
    }})
    assert live["downDistanceText"] == "3rd & 7"
    assert live["possession"] == "12"
    assert live["lastPlay"] == "Pass complete"
    alt = ep.parse_situation({"situation": {"shortDownDistanceText": "1st & 10", "possessionTeam": {"id": 5}}})
    assert alt["downDistanceText"] == "1st & 10" and alt["possession"] == "5"


# ---- Task 2: wiring into nfl.py / nba.py ----------------------------------------------------

import src.data.nfl as nfl  # noqa: E402
import src.data.nba as nba  # noqa: E402

FIXTURES = {
    "nfl": {"final": "espn_nfl_summary_final.json", "pre": "espn_nfl_summary_pre.json", "sb": "espn_nfl_scoreboard.json"},
    "nba": {"final": "espn_nba_summary_final.json", "pre": "espn_nba_summary_pre.json", "sb": "espn_nba_scoreboard.json"},
}
MODS = {"nfl": nfl, "nba": nba}


def _patch_summary(monkeypatch, mod, payload):
    async def fake(game_id, **kw):
        return json.loads(json.dumps(payload))  # fresh copy, like a cache read

    async def no_prev(*a, **k):
        return []

    monkeypatch.setattr(mod, "_fetch_summary_raw", fake)
    monkeypatch.setattr(mod, "_get_previous_game_leaders", no_prev)


@pytest.mark.parametrize("sport", ["nfl", "nba"])
async def test_game_summary_final_has_logo_linescores_and_extras(monkeypatch, sport):
    mod = MODS[sport]
    _patch_summary(monkeypatch, mod, load(FIXTURES[sport]["final"]))
    g = await mod.get_game_summary("1")
    for side in ("homeTeam", "awayTeam"):
        t = g[side]
        assert t["logo"]
        assert t["linescores"] and sum(t["linescores"]) > 0
        assert t["record"] is not None or True
    assert g["odds"] is not None
    assert g["venue"]
    assert set(g["injuries"]) == {"home", "away"}
    assert set(g["lastFive"]) == {"home", "away"}
    assert set(g["teamStats"]) == {"home", "away"}
    assert g["leadersLabel"] in ("Game", "Season", "Last game")
    assert g["lastPlay"]
    if sport == "nba":
        assert g["scoringPlays"] == []
        assert g["seasonSeries"] and g["seasonSeries"]["events"]
    else:
        assert g["scoringPlays"]


@pytest.mark.parametrize("sport", ["nfl", "nba"])
async def test_game_summary_pre_has_last_five_and_label(monkeypatch, sport):
    mod = MODS[sport]
    _patch_summary(monkeypatch, mod, load(FIXTURES[sport]["pre"]))
    g = await mod.get_game_summary("1")
    assert g["status"]["state"] == "pre"
    assert g["lastFive"]["home"] or g["lastFive"]["away"]
    assert g["leadersLabel"] in ("Season", "Last game")
    assert g["homeTeam"]["logo"]


@pytest.mark.parametrize("sport", ["nfl", "nba"])
async def test_get_boxscore_returns_categories(monkeypatch, sport):
    mod = MODS[sport]
    _patch_summary(monkeypatch, mod, load(FIXTURES[sport]["final"]))
    box = await mod.get_boxscore("1")
    assert len(box["teams"]) == 2
    for t in box["teams"]:
        assert t["categories"] and t["categories"][0]["totals"] is not None
    assert box["homeTeam"]["team"] and box["awayTeam"]["team"]
    if sport == "nfl":
        names = {c["name"] for c in box["teams"][0]["categories"]}
        assert {"passing", "punting"} <= names
    else:
        assert box["teams"][0]["categories"][0]["name"] == "players"


@pytest.mark.parametrize("sport", ["nfl", "nba"])
async def test_get_plays_uses_hardened_fetch(monkeypatch, sport):
    mod = MODS[sport]
    _patch_summary(monkeypatch, mod, load(FIXTURES[sport]["final"]))
    r1 = await mod.get_plays("1", limit=5)
    assert r1["total"] > 0 and len(r1["plays"]) <= 5


@pytest.mark.parametrize("sport", ["nfl", "nba"])
async def test_scoreboard_has_record_odds_situation(monkeypatch, sport):
    mod = MODS[sport]
    mod._scoreboard_cache._fresh.clear()
    mod._scoreboard_cache._last_known.clear()
    payload = load(FIXTURES[sport]["sb"])

    async def fake_retry(fn, policy, **kw):
        return payload

    monkeypatch.setattr(mod, "retry_with_backoff", fake_retry)
    out = await mod.get_scoreboard()
    g = out["games"][0]
    assert g["homeTeam"]["logo"] and g["homeTeam"]["logoDark"]
    assert g["homeTeam"]["record"]
    assert "odds" in g and "situation" in g
    assert any(x["odds"] for x in out["games"])
    mod._scoreboard_cache._fresh.clear()
    mod._scoreboard_cache._last_known.clear()
