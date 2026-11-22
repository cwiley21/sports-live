"""Round-trip: data-layer output must survive the Pydantic response models (nothing stripped)."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import main
import src.data.nba as nba
import src.data.nfl as nfl

FIX = Path(__file__).parent / "fixtures"
MODS = {"nfl": nfl, "nba": nba}
FILES = {
    "nfl": {"final": "espn_nfl_summary_final.json", "sb": "espn_nfl_scoreboard.json"},
    "nba": {"final": "espn_nba_summary_final.json", "sb": "espn_nba_scoreboard.json"},
}


def load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def _patch_summary(monkeypatch, mod, payload):
    async def fake(game_id, **kw):
        return json.loads(json.dumps(payload))

    async def no_prev(*a, **k):
        return []

    monkeypatch.setattr(mod, "_fetch_summary_raw", fake)
    monkeypatch.setattr(mod, "_get_previous_game_leaders", no_prev)


@pytest.mark.parametrize("sport", ["nfl", "nba"])
async def test_scoreboard_keys_survive(monkeypatch, sport):
    mod = MODS[sport]
    mod._scoreboard_cache._fresh.clear()
    mod._scoreboard_cache._last_known.clear()
    payload = load(FILES[sport]["sb"])

    async def fake_retry(fn, policy, **kw):
        return payload

    monkeypatch.setattr(mod, "retry_with_backoff", fake_retry)
    raw = await mod.get_scoreboard()
    mod._scoreboard_cache._fresh.clear()
    mod._scoreboard_cache._last_known.clear()
    out = main.GamesResponse.model_validate(raw).model_dump()
    g = out["games"][0]
    assert g["homeTeam"]["logoDark"] and g["homeTeam"]["record"]
    assert "situation" in g
    with_odds = [x for x in out["games"] if x["odds"]]
    assert with_odds and "details" in with_odds[0]["odds"]


@pytest.mark.parametrize("sport", ["nfl", "nba"])
async def test_game_detail_keys_survive(monkeypatch, sport):
    mod = MODS[sport]
    _patch_summary(monkeypatch, mod, load(FILES[sport]["final"]))
    out = main.GameDetail.model_validate(await mod.get_game_summary("1")).model_dump()
    assert out["homeTeam"]["logo"] and out["homeTeam"]["logoDark"]
    assert out["homeTeam"]["linescores"]
    assert out["odds"]["details"]
    assert out["injuries"]["home"] is not None and "away" in out["injuries"]
    assert "lastFive" in out and out["lastFive"]["home"] is not None
    assert out["teamStats"]["home"] and out["teamStats"]["home"][0]["label"]
    assert out["leadersLabel"]
    assert "venue" in out and "lastPlay" in out and "seasonSeries" in out


@pytest.mark.parametrize("sport", ["nfl", "nba"])
async def test_boxscore_keys_survive(monkeypatch, sport):
    mod = MODS[sport]
    _patch_summary(monkeypatch, mod, load(FILES[sport]["final"]))
    out = main.BoxScoreResponse.model_validate(await mod.get_boxscore("1")).model_dump()
    cat = out["homeTeam"]["categories"][0]
    assert cat["totals"] and cat["labels"] and cat["athletes"]
    assert cat["athletes"][0]["stats"]
    assert out["homeTeam"]["teamStats"]
    assert out["teams"]
    assert "players" not in out["homeTeam"]


def test_games_endpoint_exposes_logo(monkeypatch):
    payload = load(FILES["nfl"]["sb"])

    async def fake_retry(fn, policy, **kw):
        return payload

    nfl._scoreboard_cache._fresh.clear()
    nfl._scoreboard_cache._last_known.clear()
    monkeypatch.setattr(nfl, "retry_with_backoff", fake_retry)
    main.scoreboard_cache.clear()
    main.game_cache.clear()

    async def fake_detail(game_id):
        return await nfl.get_game_summary(game_id)

    _patch_summary(monkeypatch, nfl, load(FILES["nfl"]["final"]))
    client = TestClient(main.app)
    r = client.get("/games")
    assert r.status_code == 200
    assert r.json()["games"][0]["homeTeam"]["logo"]
    r = client.get("/games/401872980")
    assert r.status_code == 200
    body = r.json()
    assert body["homeTeam"]["logo"] and body["odds"]["details"]
    nfl._scoreboard_cache._fresh.clear()
    nfl._scoreboard_cache._last_known.clear()
    main.game_cache.clear()
    main.scoreboard_cache.clear()
