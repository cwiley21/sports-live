"""Public NBA routes: models for one game and the schedule routes (15.1-05)."""
from datetime import date, datetime, timezone

import pytest

from src.api import nba_schedule
from src.api.lab_public import ModelsResponse
from tests.lab._live_helpers import insert_prediction, published_version
from tests.lab._nba_helpers import add_nba_game

NBA_KEY, NFL_KEY = "nba_gw_logit_perf", "nfl_gw_matchup_perf"
URL = "/analytics/nba/games/{}/models"
NFL_URL = "/analytics/nfl/games/{}/models"
FORBIDDEN = {"features_json", "fit_json", "spec_json", "recipe_json", "spec_hash", "values", "coefficients",
             "features", "training_window_json", "gate_json", "published_by", "created_by"}
SLATE, SEASONS, LOOKUP = "/analytics/nba/schedule/slate", "/analytics/nba/schedule/seasons", "/analytics/nba/schedule/lookup"
NOW = datetime(2026, 1, 20, 12, 0, tzinfo=timezone.utc)


def _keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from _keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _keys(v)


def _headers_ok(r):
    assert r.headers["cache-control"] == "public, max-age=60"
    assert r.headers["vary"].startswith("Authorization, Cookie")


@pytest.fixture
def env(lab_db, lab_client, monkeypatch):
    monkeypatch.setattr(nba_schedule, "_utc_now", lambda: NOW)
    add_nba_game(lab_db, "4010001", 2026, datetime(2026, 1, 16, 1, 30), "1", "2")
    lab_db.commit()
    return lab_db, lab_client


# ---- models route -------------------------------------------------------------------------------------------

def test_nba_models_state_goes_no_model_yet_then_pending_then_ok(env):
    db, client = env
    r = client.get(URL.format("4010001"))
    assert r.status_code == 200 and r.json() == {"state": "no_model_yet", "models": []}
    _headers_ok(r)

    vid = published_version(db, NBA_KEY)
    assert client.get(URL.format("4010001")).json()["state"] == "pending"

    insert_prediction(db, vid, "4010001", 0.61)
    db.commit()
    body = client.get(URL.format("4010001")).json()
    assert body["state"] == "ok"
    m = body["models"][0]
    assert m["model_key"] == NBA_KEY and m["p_home"] == pytest.approx(0.61)
    assert m["record"]["mode"] in ("live", "provisional")
    _headers_ok(client.get(URL.format("4010001")))


def test_nba_version_never_on_nfl_route(env):
    db, client = env
    vid = published_version(db, NBA_KEY)
    insert_prediction(db, vid, "4010001", 0.61)
    db.commit()
    from tests.lab._league import seed_league
    seed_league(db)
    from tests.lab._live_helpers import E1
    assert client.get(NFL_URL.format(E1)).json() == {"state": "no_model_yet", "models": []}


def test_nfl_version_never_on_nba_route(env):
    db, client = env
    published_version(db, NFL_KEY)
    assert client.get(URL.format("4010001")).json() == {"state": "no_model_yet", "models": []}


def test_ineligible_and_unknown_games_are_200_no_model_yet(env):
    db, client = env
    vid = published_version(db, NBA_KEY)
    add_nba_game(db, "4010002", 2026, datetime(2026, 4, 20, 23, 0), "1", "2", season_type=3)
    add_nba_game(db, "4010003", 2026, datetime(2025, 10, 5, 23, 0), "1", "2", season_type=1)
    add_nba_game(db, "4010004", 2026, datetime(2026, 1, 17, 23, 0), "1", "2", sport="nfl")
    db.commit()
    for gid in ("4010002", "4010003", "4010004", "999999"):
        insert_prediction(db, vid, gid, 0.6)
        db.commit()
        r = client.get(URL.format(gid))
        assert r.status_code == 200 and r.json() == {"state": "no_model_yet", "models": []}, gid
    assert client.get(URL.format("abc")).status_code == 422


def test_nba_response_walks_clean_and_model_is_strict(env):
    db, client = env
    vid = published_version(db, NBA_KEY)
    insert_prediction(db, vid, "4010001", 0.61, fit_json={"secret": 1})
    db.commit()
    body = client.get(URL.format("4010001")).json()
    assert not (set(_keys(body)) & FORBIDDEN)
    with pytest.raises(Exception):
        ModelsResponse(state="ok", models=[], extra_key=1)


def test_provisional_nba_publication_carries_label_and_backtest(env):
    db, client = env
    vid = published_version(db, NBA_KEY, rows=[])        # no live record yet -> provisional
    body = client.get(URL.format("4010001")).json()
    assert body["state"] == "pending"
    rec = body["models"][0]["record"]
    if rec["mode"] == "provisional":
        assert rec["label"] == "Provisional, backtest record only" and rec["backtest"] is not None
    assert not (set(_keys(body)) & FORBIDDEN)


# ---- schedule routes ----------------------------------------------------------------------------------------

def test_seasons_route(env):
    _, client = env
    r = client.get(SEASONS)
    assert r.status_code == 200
    _headers_ok(r)
    body = r.json()
    assert set(body) == {"current", "seasons"}
    s = body["seasons"][0]
    assert set(s) == {"season", "first_date", "last_date", "n_games"}
    assert s["season"] == 2026 and s["first_date"] == "2026-01-15" and s["last_date"] == "2026-01-15"
    assert body["current"] == {"season": 2026, "date": "2026-01-15"}


def test_slate_places_0130_utc_tip_on_previous_eastern_date(env):
    _, client = env
    r = client.get(SLATE, params={"date": "2026-01-15"})
    assert r.status_code == 200
    _headers_ok(r)
    body = r.json()
    assert body["date"] == "2026-01-15" and len(body["games"]) == 1
    g = body["games"][0]
    assert set(g) == {"espn_id", "season", "tip_off_utc", "home", "away", "home_id", "away_id", "home_score",
                      "away_score", "status", "model_eligible"}
    assert g["espn_id"] == "4010001" and g["model_eligible"] is True and g["status"] == "final" or g["status"] == "postponed"
    assert client.get(SLATE, params={"date": "2026-01-16"}).json()["games"] == []


def test_slate_rejects_bad_dates(env):
    _, client = env
    r = client.get(SLATE, params={"date": "15-01-2026"})
    assert r.status_code == 422 and r.json()["error"] == "invalid_date"
    r = client.get(SLATE, params={"date": "2026-02-30"})
    assert r.status_code == 422 and r.json()["error"] == "invalid_date"
    r = client.get(SLATE, params={"date": "2016-09-30"})
    assert r.status_code == 422 and r.json()["error"] == "date_out_of_range"
    r = client.get(SLATE, params={"date": "2027-12-31"})
    assert r.status_code == 422 and r.json()["error"] == "date_out_of_range"
    assert client.get(SLATE).status_code == 422


def test_lookup(env):
    _, client = env
    r = client.get(LOOKUP, params={"espn_id": "4010001"})
    assert r.status_code == 200
    _headers_ok(r)
    assert r.json()["espn_id"] == "4010001" and r.json()["season"] == 2026 and r.json()["date"] == "2026-01-15"
    assert set(r.json()) == {"espn_id", "season", "date", "status"}
    r = client.get(LOOKUP, params={"espn_id": "777"})
    assert r.status_code == 404 and r.json()["error"] == "not_found"
    assert client.get(LOOKUP, params={"espn_id": "abc"}).status_code == 422


def test_route_table_has_nba_schedule_paths():
    import main
    paths = set(main.app.openapi()["paths"])
    assert "/analytics/nba/schedule/slate" in paths
    assert "/analytics/nba/games/{espn_game_id}/models" in paths
