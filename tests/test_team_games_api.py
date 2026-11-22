"""GET /teams/{sport}/{team_id}/games: stored schedule/results plus bounded ESPN fallback."""
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

import main
import src.api.players as players_api
import src.data.features as features
from src.core.database import get_db
from src.core.resilience import CircuitBreaker
from src.models import Game
from tests._pgdb import pg_engine

NOW = datetime(2025, 11, 20, 12, 0, 0)
NFL_TEAM, NFL_OPP = "12", "7"      # KC, DEN
NBA_TEAM, NBA_OPP = "1", "2"        # ATL, BOS


def seed(db, sport, gid, season, day, home, away, hs=None, as_=None, state="pre", completed=False):
    db.add(Game(
        espn_id=gid, sport=sport, season=season, season_type=2,
        game_date=None if day is None else NOW + timedelta(days=day),
        home_team_id=home, home_team_abbr=f"H{home}", away_team_id=away, away_team_abbr=f"A{away}",
        home_score=hs, away_score=as_, state=state, completed=completed,
    ))


@pytest.fixture()
def db():
    s = sessionmaker(bind=pg_engine())()
    yield s
    s.close()


@pytest.fixture()
def client(monkeypatch):
    factory = sessionmaker(bind=pg_engine())

    def override():
        d = factory()
        try:
            yield d
        finally:
            d.close()

    main.app.dependency_overrides[get_db] = override
    monkeypatch.setattr(players_api, "_now", lambda: NOW)
    monkeypatch.setattr(players_api, "_today", lambda: date(2025, 11, 20))
    monkeypatch.setattr(features, "espn_circuit_breaker", CircuitBreaker("espn_test_games", 5, 60))
    features._schedule_cache.clear()
    features._schedule_fail_cache.clear()
    yield TestClient(main.app)
    main.app.dependency_overrides.pop(get_db, None)


@pytest.fixture()
def provider(monkeypatch):
    """Mock the ESPN transport; records calls. Set provider.payload / provider.error."""
    class P:
        payload = None
        error = None
        calls: list = []
    p = P()
    p.calls = []

    async def fake_get_json(url, *, params=None, timeout=5.0, client_factory=None):
        p.calls.append((url, params))
        if p.error:
            raise p.error
        return p.payload

    monkeypatch.setattr(features.espn_transport, "get_json", fake_get_json)
    return p


def espn_event(eid, when, home, away, state="pre", completed=False, year=2025, hs=None, as_=None):
    return {
        "id": eid, "date": when.strftime("%Y-%m-%dT%H:%MZ"), "season": {"year": year, "type": 2},
        "competitions": [{
            "status": {"type": {"state": state, "completed": completed, "name": "STATUS_SCHEDULED"}},
            "competitors": [
                {"homeAway": "home", "team": {"id": home}, "score": hs},
                {"homeAway": "away", "team": {"id": away}, "score": as_},
            ],
        }],
    }


def seed_three_upcoming(db, sport, team, opp):
    for i in range(3):
        seed(db, sport, f"u{i}", 2025 if sport == "nfl" else 2026, 7 * (i + 1), team, opp)


# ---------------- contract / stored data ----------------

def test_nfl_upcoming_and_completed_shape_and_order(client, db, provider):
    seed(db, "nfl", "g_late", 2025, 14, NFL_TEAM, NFL_OPP)
    seed(db, "nfl", "g_soon", 2025, 3, NFL_OPP, NFL_TEAM)
    seed(db, "nfl", "g_third", 2025, 21, NFL_TEAM, "9")
    seed(db, "nfl", "r_old", 2025, -14, NFL_TEAM, NFL_OPP, 20, 10, "post", True)
    seed(db, "nfl", "r_new", 2025, -7, NFL_OPP, NFL_TEAM, 30, 17, "post", True)
    db.commit()
    r = client.get(f"/teams/nfl/{NFL_TEAM}/games")
    assert r.status_code == 200
    j = r.json()
    assert r.headers["cache-control"] == "public, max-age=30"
    assert (j["sport"], j["season"], j["current_season"], j["upcoming_status"]) == ("nfl", 2025, 2025, "ok")
    assert j["team"]["id"] == NFL_TEAM and j["team"]["abbr"] == "KC"
    assert [g["game_id"] for g in j["upcoming"]] == ["g_soon", "g_late", "g_third"]
    soon = j["upcoming"][0]
    assert soon["is_home"] is False and soon["opponent_id"] == NFL_OPP and soon["opponent_label"] == "DEN"
    assert soon["start_time"] == "2025-11-23T12:00:00Z" and soon["result"] is None
    assert j["upcoming"][1]["is_home"] is True
    assert [g["game_id"] for g in j["completed"]] == ["r_new", "r_old"]
    new = j["completed"][0]  # away team lost 17-30: perspective flips
    assert (new["team_score"], new["opponent_score"], new["result"], new["is_home"]) == (17, 30, "L", False)
    assert j["completed"][1]["result"] == "W"
    assert provider.calls == []  # three stored upcoming games: no provider request


def test_nba_uses_ending_year_season_and_perspective(client, db, provider):
    seed_three_upcoming(db, "nba", NBA_TEAM, NBA_OPP)
    seed(db, "nba", "n_win", 2026, -3, NBA_TEAM, NBA_OPP, 110, 100, "post", True)
    seed(db, "nba", "n_away_loss", 2026, -5, NBA_OPP, NBA_TEAM, 99, 90, "post", True)
    seed(db, "nba", "n_old_season", 2025, -300, NBA_TEAM, NBA_OPP, 99, 90, "post", True)
    db.commit()
    j = client.get(f"/teams/nba/{NBA_TEAM}/games").json()
    assert j["season"] == 2026 == j["current_season"]
    assert [g["result"] for g in j["completed"]] == ["W", "L"]
    assert len(j["upcoming"]) == 3 and j["team"]["abbr"] == "ATL"


def test_ties_zero_scores_and_status_filtering(client, db, provider):
    seed_three_upcoming(db, "nfl", NFL_TEAM, NFL_OPP)
    seed(db, "nfl", "tie", 2025, -1, NFL_TEAM, NFL_OPP, 20, 20, "post", True)
    seed(db, "nfl", "zero", 2025, -2, NFL_TEAM, NFL_OPP, 0, 0, "post", True)
    seed(db, "nfl", "shutout", 2025, -3, NFL_TEAM, NFL_OPP, 0, 3, "post", True)
    seed(db, "nfl", "noscore", 2025, -4, NFL_TEAM, NFL_OPP, None, None, "post", True)
    seed(db, "nfl", "live", 2025, 0, NFL_TEAM, NFL_OPP, 3, 0, "in", False)
    seed(db, "nfl", "canceled", 2025, 5, NFL_TEAM, NFL_OPP, None, None, "canceled", False)
    seed(db, "nfl", "postponed", 2025, 6, NFL_TEAM, NFL_OPP, None, None, "postponed", False)
    seed(db, "nfl", "nodate", 2025, None, NFL_TEAM, NFL_OPP)
    seed(db, "nfl", "elapsed_pre", 2025, -9, NFL_TEAM, NFL_OPP, None, None, "pre", False)
    db.commit()
    j = client.get(f"/teams/nfl/{NFL_TEAM}/games").json()
    done = {g["game_id"]: g for g in j["completed"]}
    assert set(done) == {"tie", "zero", "shutout"}
    assert done["tie"]["result"] == "T" and done["zero"]["result"] == "T"
    assert done["shutout"]["result"] == "L" and done["shutout"]["team_score"] == 0
    assert {g["game_id"] for g in j["upcoming"]} == {"u0", "u1", "u2"}


def test_scoreboard_settled_final_counts_before_box_ingestion(client, db, provider):
    seed_three_upcoming(db, "nfl", NFL_TEAM, NFL_OPP)
    # Scoreboard stub: state post with scores, `completed` not yet set by box ingestion.
    seed(db, "nfl", "settled", 2025, -1, NFL_TEAM, NFL_OPP, 27, 20, "post", None)
    seed(db, "nfl", "settled_false", 2025, -2, NFL_OPP, NFL_TEAM, 14, 10, "post", False)
    seed(db, "nfl", "post_noscore", 2025, -3, NFL_TEAM, NFL_OPP, None, None, "post", None)
    seed(db, "nfl", "boxed", 2025, -8, NFL_TEAM, NFL_OPP, 17, 3, "post", True)
    db.commit()
    j = client.get(f"/teams/nfl/{NFL_TEAM}/games").json()
    assert [g["game_id"] for g in j["completed"]] == ["settled", "settled_false", "boxed"]
    first = j["completed"][0]
    assert (first["team_score"], first["opponent_score"], first["result"]) == (27, 20, "W")
    assert j["completed"][1]["result"] == "L"
    assert {g["game_id"] for g in j["upcoming"]} == {"u0", "u1", "u2"}


def test_explicit_historical_season_is_db_only(client, db, provider):
    seed(db, "nfl", "h1", 2023, -700, NFL_TEAM, NFL_OPP, 24, 21, "post", True)
    db.commit()
    j = client.get(f"/teams/nfl/{NFL_TEAM}/games?season=2023").json()
    assert j["season"] == 2023 and j["current_season"] == 2025 and j["upcoming_status"] == "ok"
    assert [g["game_id"] for g in j["completed"]] == ["h1"] and j["upcoming"] == []
    assert provider.calls == []


@pytest.mark.parametrize("url", [
    "/teams/nfl/999/games", "/teams/nba/12345/games", "/teams/nba/31/games",
])
def test_unknown_team_is_404(client, url):
    assert client.get(url).status_code == 404


@pytest.mark.parametrize("url", [
    "/teams/mlb/1/games", "/teams/nfl/abc/games", "/teams/nfl/1234567/games",
    "/teams/nfl/12/games?season=1900", "/teams/nfl/12/games?season=x", "/teams/nfl/12/games?season=9999",
])
def test_invalid_input_is_422(client, url):
    assert client.get(url).status_code == 422


# ---------------- fallback / provider ----------------

def test_fallback_fills_missing_upcoming_and_dedupes(client, db, provider):
    seed(db, "nfl", "dup", 2025, 7, NFL_TEAM, NFL_OPP)
    seed(db, "nfl", "stored_final", 2025, 14, NFL_TEAM, NFL_OPP, 10, 7, "post", True)
    db.commit()
    provider.payload = {"season": {"year": 2025}, "events": [
        espn_event("dup", NOW + timedelta(days=7), NFL_TEAM, NFL_OPP),
        # stale provider snapshot says "pre" but stored already finalized: stored wins, no link duplicate
        espn_event("stored_final", NOW + timedelta(days=14), NFL_TEAM, NFL_OPP),
        espn_event("p1", NOW + timedelta(days=21), NFL_OPP, NFL_TEAM),
        espn_event("p2", NOW + timedelta(days=28), NFL_TEAM, "9"),
        espn_event("p_other_season", NOW + timedelta(days=35), NFL_TEAM, "9", year=2024),
        espn_event("p_done", NOW + timedelta(days=-3), NFL_TEAM, "9", state="post", completed=True),
        {"id": "p_bad", "date": "garbage", "competitions": []},
    ]}
    j = client.get(f"/teams/nfl/{NFL_TEAM}/games").json()
    assert [g["game_id"] for g in j["upcoming"]] == ["dup", "p1", "p2"]
    assert [g["game_id"] for g in j["completed"]] == ["stored_final"]
    assert j["upcoming_status"] == "ok"
    assert len(provider.calls) == 1
    url, params = provider.calls[0]
    assert "/football/nfl/teams/12/schedule" in url and params == {"season": 2025}
    # second call served from the short success cache
    client.get(f"/teams/nfl/{NFL_TEAM}/games")
    assert len(provider.calls) == 1


def test_nba_fallback_uses_nba_provider_path(client, db, provider):
    provider.payload = {"season": {"year": 2026}, "events": [
        espn_event("n1", NOW + timedelta(days=2), NBA_TEAM, NBA_OPP, year=2026)]}
    j = client.get(f"/teams/nba/{NBA_TEAM}/games").json()
    assert [g["game_id"] for g in j["upcoming"]] == ["n1"]
    assert "/basketball/nba/teams/1/schedule" in provider.calls[0][0]
    assert provider.calls[0][1] == {"season": 2026}


def test_provider_failure_is_degraded_not_error(client, db, provider):
    import httpx
    seed(db, "nfl", "only", 2025, 7, NFL_TEAM, NFL_OPP)
    seed(db, "nfl", "fin", 2025, -7, NFL_TEAM, NFL_OPP, 3, 0, "post", True)
    db.commit()
    provider.error = httpx.ConnectError("secret-host.internal refused")
    r = client.get(f"/teams/nfl/{NFL_TEAM}/games")
    assert r.status_code == 200
    j = r.json()
    assert j["upcoming_status"] == "degraded" and len(j["upcoming"]) == 1
    assert [g["game_id"] for g in j["completed"]] == ["fin"]
    assert "secret-host" not in r.text


def test_provider_failure_with_no_stored_upcoming_is_unavailable(client, db, provider):
    import httpx
    provider.error = httpx.ConnectError("down")
    j = client.get(f"/teams/nfl/{NFL_TEAM}/games").json()
    assert j["upcoming_status"] == "unavailable" and j["upcoming"] == []


def test_validated_empty_season_is_ok_but_unconfirmed_empty_is_unavailable(client, db, provider):
    provider.payload = {"season": {"year": 2025}, "events": []}
    assert client.get(f"/teams/nfl/{NFL_TEAM}/games").json()["upcoming_status"] == "ok"
    features._schedule_cache.clear()
    features._schedule_fail_cache.clear()
    provider.payload = {"events": []}  # no season evidence anywhere
    assert client.get(f"/teams/nfl/{NFL_TEAM}/games").json()["upcoming_status"] == "unavailable"
    features._schedule_cache.clear()
    features._schedule_fail_cache.clear()
    provider.payload = {"season": {"year": 2024}, "events": [espn_event("x", NOW + timedelta(days=1), NFL_TEAM, "9", year=2024)]}
    j = client.get(f"/teams/nfl/{NFL_TEAM}/games").json()
    assert j["upcoming_status"] == "unavailable" and j["upcoming"] == []


def test_provider_failure_is_negatively_cached_with_single_attempt(client, db, provider, monkeypatch):
    import httpx
    sleeps: list = []

    async def no_sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr("src.core.resilience.asyncio.sleep", no_sleep)
    provider.error = httpx.ConnectError("down")
    for _ in range(3):
        j = client.get(f"/teams/nfl/{NFL_TEAM}/games").json()
        assert j["upcoming_status"] == "unavailable"
    assert len(provider.calls) == 1 and sleeps == []  # one attempt, then served from the fail cache
    # Unconfirmed payloads are negatively cached too; the key is per (sport, team, season).
    provider.error = None
    provider.payload = {"events": []}
    client.get(f"/teams/nba/{NBA_TEAM}/games")
    client.get(f"/teams/nba/{NBA_TEAM}/games")
    assert len(provider.calls) == 2
    # After the short window expires the fallback is tried again and a success is cached.
    features._schedule_fail_cache.clear()
    provider.payload = {"season": {"year": 2025}, "events": [
        espn_event("after", NOW + timedelta(days=2), NFL_TEAM, NFL_OPP)]}
    j = client.get(f"/teams/nfl/{NFL_TEAM}/games").json()
    assert j["upcoming_status"] == "ok" and [g["game_id"] for g in j["upcoming"]] == ["after"]
    assert len(provider.calls) == 3
    assert features._schedule_fail_cache.ttl == 60


def test_malformed_provider_payload_is_unavailable(client, db, provider):
    provider.payload = {"events": "nope"}
    assert client.get(f"/teams/nfl/{NFL_TEAM}/games").json()["upcoming_status"] == "unavailable"


def test_event_season_evidence_without_response_year(client, db, provider):
    provider.payload = {"events": [espn_event("e1", NOW + timedelta(days=4), NFL_TEAM, "9")]}
    j = client.get(f"/teams/nfl/{NFL_TEAM}/games").json()
    assert [g["game_id"] for g in j["upcoming"]] == ["e1"] and j["upcoming_status"] == "ok"
