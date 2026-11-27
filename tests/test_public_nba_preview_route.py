"""NBA game card preview inside the existing models route (plan 17-07 task 4). Test database only."""
from datetime import datetime

import pytest

from src.api import lab_public
from src.config.settings import settings
from tests.lab._live_helpers import insert_prediction, published_version
from tests.lab._nba_helpers import add_nba_game
from tests.lab.conftest import lab_client, lab_db  # noqa: F401  (shared fixtures live under tests/lab)

KEY = "nba_gw_logit_perf"
URL = "/analytics/nba/games/{}/models"
FORBIDDEN = {"features_json", "fit_json", "spec_json", "recipe_json", "spec_hash", "values", "coefficients",
             "features", "gate_json", "intercept"}
HINT = "Preview: computed now from the current inputs. The official number is recorded shortly before tipoff."


def _keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from _keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _keys(v)


@pytest.fixture(autouse=True)
def _provisional_on(monkeypatch):
    monkeypatch.setattr(settings, "lab_provisional_enabled", True)


@pytest.fixture
def env(lab_db, lab_client, monkeypatch):
    add_nba_game(lab_db, "4020001", 2026, datetime(2026, 1, 16, 1, 30), "1", "2")
    add_nba_game(lab_db, "4020002", 2026, datetime(2026, 1, 10, 1, 30), "1", "2", home_score=100, away_score=90)
    vid = published_version(lab_db, KEY, rows=[])
    lab_db.commit()
    return lab_db, lab_client, vid


def _fake(p=0.63, calls=None):
    async def fake(factory, version, espn_game_id, now=None, **kw):
        if calls is not None:
            calls.append(espn_game_id)
        return {"p_home": p}
    return fake


def test_nba_preview_before_official(env, monkeypatch):
    db, client, _vid = env
    monkeypatch.setattr(lab_public, "preview_nba_game_async", _fake())
    r = client.get(URL.format("4020001"))
    assert r.status_code == 200
    body = r.json()
    assert body["state"] == "pending"
    m = body["models"][0]
    assert m["p_home"] is None
    assert m["preview"] == {"p_home": pytest.approx(0.63), "source": "preview", "hint": HINT}
    assert r.headers["cache-control"] == "public, max-age=60"
    lab_public.NbaModelsResponse.model_validate(body)
    assert not (set(_keys(body)) & FORBIDDEN)
    with pytest.raises(Exception):
        lab_public.NbaPreviewOut(p_home=0.5, source="preview", hint="x", coefficients=[1])


def test_nba_official_replaces_preview(env, monkeypatch):
    db, client, vid = env
    insert_prediction(db, vid, "4020001", 0.58)
    db.commit()
    calls = []
    monkeypatch.setattr(lab_public, "preview_nba_game_async", _fake(calls=calls))
    m = client.get(URL.format("4020001")).json()["models"][0]
    assert m["p_home"] == pytest.approx(0.58) and m["preview"] is None
    assert calls == []


def test_nba_preview_failure_null(env, monkeypatch):
    db, client, _vid = env

    async def boom(*a, **kw):
        raise RuntimeError("secret internals")
    monkeypatch.setattr(lab_public, "preview_nba_game_async", boom)
    r = client.get(URL.format("4020001"))
    assert r.status_code == 200 and r.json()["models"][0]["preview"] is None and "secret" not in r.text

    monkeypatch.setattr(lab_public, "preview_nba_game_async", _none)
    assert client.get(URL.format("4020001")).json()["models"][0]["preview"] is None


async def _none(*a, **kw):
    return None


def test_nba_no_preview_for_a_played_game(env, monkeypatch):
    db, client, _vid = env
    calls = []
    monkeypatch.setattr(lab_public, "preview_nba_game_async", _fake(calls=calls))
    m = client.get(URL.format("4020002")).json()["models"][0]
    assert m["preview"] is None and calls == []


def test_nba_unknown_game_unchanged(env):
    _db, client, _vid = env
    assert client.get(URL.format("999999")).json() == {"state": "no_model_yet", "models": []}
