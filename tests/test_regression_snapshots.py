"""Route-level characterization snapshots of the current ESPN-backed behaviour.

Every optional provider flag is off, ESPN is an httpx.MockTransport serving fixture JSON, and the
real routes run through TestClient(main.app). Snapshots were written against the post-Phase-10
tree (and after commit 6cf153c, NBA pregame topPerformers from season leaders) and BEFORE any
Phase 11 refactor. Never regenerate them to make a refactor pass (UPDATE_SNAPSHOTS=1 is a
reviewed act). Phase 10 live paths are not pinned; only the pregame placement branch is.
"""

from tests._pgdb import pg_engine
import copy
import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

import main
import src.data.mlb as mlb
import src.data.nba as nba
import src.data.nfl as nfl
from src.config import settings
from src.core import upstream
from src.core.database import get_db
from src.core.resilience import CircuitBreaker
from src.models import Game, Player, PlayerGameStat
from tests._snapshot import assert_matches_snapshot, snapshot_path

FIX = Path(__file__).parent / "fixtures"
SEED = json.loads((FIX / "providers" / "espn_seed.json").read_text(encoding="utf-8"))

PINNED = [
    "scoreboard_nfl", "scoreboard_nba", "scoreboard_mlb",
    "game_detail_nfl", "game_detail_nba", "game_detail_mlb",
    "player_page_nfl", "player_overview_nfl",
    "pregame_placement_nfl", "my_predictions_after_placement_nfl",
]

NFL_PRE_ID = "401872994"
NBA_PRE_ID = "401898402"
MLB_PRE_ID = "401816943"
FUTURE_START = "2099-01-01T00:00Z"


def _load(path):
    return json.loads((FIX / path).read_text(encoding="utf-8"))


def _future(summary):
    summary = copy.deepcopy(summary)
    summary["header"]["competitions"][0]["date"] = FUTURE_START
    return summary


def _handler(request: httpx.Request) -> httpx.Response:
    url = urlparse(str(request.url))
    path, query = url.path, parse_qs(url.query)
    if path.endswith("/football/nfl/scoreboard"):
        return httpx.Response(200, json=_load("espn_nfl_scoreboard.json"))
    if path.endswith("/basketball/nba/scoreboard"):
        return httpx.Response(200, json=_load("espn_nba_scoreboard.json"))
    if path.endswith("/baseball/mlb/scoreboard"):
        return httpx.Response(200, json=_load("mlb/scoreboard_day.json"))
    if path.endswith("/football/nfl/summary") and query.get("event") == [NFL_PRE_ID]:
        return httpx.Response(200, json=_future(_load("espn_nfl_summary_pre.json")))
    if path.endswith("/basketball/nba/summary") and query.get("event") == [NBA_PRE_ID]:
        return httpx.Response(200, json=_load("espn_nba_summary_pre.json"))
    if path.endswith("/baseball/mlb/summary") and query.get("event") == [MLB_PRE_ID]:
        return httpx.Response(200, json=_load("mlb/summary_pre.json"))
    if "/teams/" in path and path.endswith("/schedule"):  # previous-game leaders: no history
        return httpx.Response(200, json={"events": []})
    raise AssertionError(f"characterization handler does not know {request.url}")


@pytest.fixture(autouse=True)
def _pinned_environment(monkeypatch):
    for flag in ("nflverse_enabled", "sportradar_enabled", "nba_stats_enabled"):
        if flag in type(settings).model_fields:  # these fields arrive in 11-03
            monkeypatch.setattr(settings, flag, False)
    for mod in (nfl, nba, mlb):
        monkeypatch.setattr(mod, "espn_circuit_breaker", CircuitBreaker("snap_" + mod.__name__, 50, 60))
        for cache in (mod._scoreboard_cache, mod._live_summary_cache, mod._pregame_summary_cache):
            cache._fresh.clear()
            cache._last_known.clear()
    from src.data import odds
    odds._espn_odds_cache._fresh.clear()
    odds._espn_odds_cache._last_known.clear()
    for cache in (main.scoreboard_cache, main.game_cache, main.nba_scoreboard_cache,
                  main.nba_game_cache, main.mlb_scoreboard_cache, main.mlb_game_cache):
        cache.clear()
    for mod in (nfl, nba, mlb):
        for fn in ("_get_previous_game_leaders",):
            cache_clear = getattr(getattr(mod, fn, None), "cache_clear", None)
            if cache_clear:
                cache_clear()
    original = httpx.AsyncClient
    monkeypatch.setattr(
        upstream.httpx, "AsyncClient",
        lambda **kw: original(transport=httpx.MockTransport(_handler), **kw),
    )


@pytest.fixture()
def client():
    engine = pg_engine()

    Session = sessionmaker(bind=engine)
    db = Session()
    _seed_nfl_player(db)
    db.close()

    def override():
        session = Session()
        try:
            yield session
        finally:
            session.close()

    main.app.dependency_overrides[get_db] = override
    test_client = TestClient(main.app)
    test_client.session_factory = Session
    yield test_client
    main.app.dependency_overrides.pop(get_db, None)


def _seed_nfl_player(db):
    from datetime import date, datetime
    p1 = next(p for p in SEED["players"] if p["espn_id"] == "P1")
    g1 = next(g for g in SEED["games"] if g["espn_id"] == "G1")
    player = Player(espn_id=p1["espn_id"], sport="nfl", name=p1["name"], search_name="alex fixture",
                    position_abbr=p1["position_abbr"], current_team_id=p1["current_team_id"],
                    current_team_abbr=p1["current_team_abbr"],
                    birth_date=date.fromisoformat(p1["birth_date"]))
    game = Game(espn_id=g1["espn_id"], sport="nfl", season=g1["season"], season_type=2, week=1,
                game_date=datetime.fromisoformat(g1["game_date"]),
                home_team_id=g1["home_team_id"], home_team_abbr=g1["home_team_abbr"],
                away_team_id=g1["away_team_id"], away_team_abbr=g1["away_team_abbr"],
                home_score=g1["home_score"], away_score=g1["away_score"],
                state=g1["state"], completed=True)
    db.add_all([player, game])
    db.flush()
    db.add(PlayerGameStat(player_id=player.id, game_id=game.id, team_id="101", team_abbr="AAA",
                          opponent_team_id="102", opponent_abbr="BBB", home_away="home",
                          sport="nfl", season=2025, season_type=2, game_date=game.game_date,
                          did_not_play=False, pass_cmp=22, pass_att=31, pass_yds=285, pass_td=2,
                          pass_int=1, rush_att=3, rush_yds=11))
    db.commit()


def _snap(name, response, expected_status=200):
    assert response.status_code == expected_status, response.text
    assert_matches_snapshot(name, {"status": response.status_code, "body": response.json()})


def _shown_moneyline(client):
    """The ml price the pregame slip would show for the home team (read from the odds route)."""
    response = client.get(f"/games/{NFL_PRE_ID}/odds")
    assert response.status_code == 200, response.text
    return response.json()["home_ml_odds"]


def _placement_body(client):
    return {"prediction_type": "moneyline", "pick": "LAR", "confidence": 0.6,
            "wager_amount": 10, "shown_odds": _shown_moneyline(client)}


# (snapshot name, method, path factory, body factory). Order matters: my-predictions follows placement.
PINNED_CASES = [
    ("scoreboard_nfl", "GET", lambda c: "/games", None),
    ("scoreboard_nba", "GET", lambda c: "/nba/games", None),
    ("scoreboard_mlb", "GET", lambda c: "/mlb/games", None),
    ("game_detail_nfl", "GET", lambda c: f"/games/{NFL_PRE_ID}", None),
    ("game_detail_nba", "GET", lambda c: f"/nba/games/{NBA_PRE_ID}", None),
    ("game_detail_mlb", "GET", lambda c: f"/mlb/games/{MLB_PRE_ID}", None),
    ("player_page_nfl", "GET", lambda c: "/players/nfl/P1", None),
    ("player_overview_nfl", "GET", lambda c: "/players/nfl/P1/overview", None),
    ("pregame_placement_nfl", "POST", lambda c: f"/games/{NFL_PRE_ID}/predict", _placement_body),
    ("my_predictions_after_placement_nfl", "GET", lambda c: "/my-predictions", None),
]


def run_case(client, case):
    """Execute one pinned case; returns (status_code, body)."""
    _name, method, path, body = case
    response = client.request(method, path(client), json=body(client) if body else None)
    return response.status_code, response.json()


def assert_case(client, name):
    case = next(c for c in PINNED_CASES if c[0] == name)
    status, body = run_case(client, case)
    assert status == 200, body
    assert_matches_snapshot(name, {"status": status, "body": body})


def test_scoreboard_nfl(client):
    assert_case(client, "scoreboard_nfl")


def test_scoreboard_nba(client):
    assert_case(client, "scoreboard_nba")


def test_scoreboard_mlb(client):
    assert_case(client, "scoreboard_mlb")


def test_game_detail_nfl(client):
    assert_case(client, "game_detail_nfl")


def test_game_detail_nba(client):
    assert_case(client, "game_detail_nba")


def test_game_detail_mlb(client):
    assert_case(client, "game_detail_mlb")


def test_player_page_nfl(client):
    assert_case(client, "player_page_nfl")


def test_player_overview_nfl(client):
    assert_case(client, "player_overview_nfl")


def test_pregame_placement_and_my_predictions_nfl(client):
    assert_case(client, "pregame_placement_nfl")
    assert_case(client, "my_predictions_after_placement_nfl")


def test_snapshots_exist_for_every_pinned_route():
    missing = [name for name in PINNED if not snapshot_path(name).exists()]
    assert not missing, f"missing snapshot files: {missing}"


# ---------------------------------------------------------------------------
# Criterion 1 / ruling 20: pinned pages never depend on provider state (11-22)
# ---------------------------------------------------------------------------
PROVIDER_TABLES = ("ProviderIdLink", "ProviderLinkEvent", "CanonicalEntity", "AnalyticsValue", "ProviderJob",
                   "ProviderHealth", "ProviderHealthEvent", "ProviderBudgetLedger", "SettlementMismatch",
                   "SettlementMismatchEvent", "UserRole", "RoleAudit")


def _row_counts(client):
    from sqlalchemy import func, select
    import src.models as models
    with client.session_factory() as db:
        return {n: db.scalar(select(func.count()).select_from(getattr(models, n))) for n in PROVIDER_TABLES}


def _assert_all_pinned_cases_match(client):
    for case in PINNED_CASES:
        assert_case(client, case[0])


def test_pages_with_provider_tables_empty(client):
    assert set(_row_counts(client).values()) == {0}
    _assert_all_pinned_cases_match(client)


def test_pages_with_provider_missing(client):
    import asyncio
    from datetime import datetime
    from src.analytics import registry as analytics_registry
    from src.analytics import store
    from src.jobs import runner
    from src.jobs import registry as job_registry
    from src.jobs.registry import FetchedUnit
    from src.linking.service import link_record
    from tests import providers_fixture
    from tests.test_link_matchers import B, case as b_case, rec

    restore = providers_fixture.install()
    try:
        class Failing:
            job_type = "snap_failing"
            provider = "fixture_a"

            async def fetch(self, ctx):
                raise RuntimeError("provider feed down")

            def apply(self, ctx, db, unit):
                pass

        job_registry.register_handler(Failing())
        analytics_registry.register_metric(analytics_registry.MetricDefinition(
            key="snap_epa", label="EPA", unit="pts", scope="season", entity_types=("player",),
            sports=("nfl",), sources=(analytics_registry.SourceBinding("fixture_a", 60),), calc_version=1,
            definition_text="stale on purpose"))
        old = datetime(2020, 1, 1)
        factory = client.session_factory
        with factory() as db:
            runner.enqueue_job(db, "fixture_a", "snap_failing", "p")
            store.write_value(db, store.AnalyticsValueIn(
                metric_key="snap_epa", source_key="fixture_a", sport="nfl", entity_type="player",
                entity_key="espn:P1", scope="season", period_key="2025", value_num=1.0,
                fetched_at=old, available_at=old))
            link_record(db, rec(b_case("players", "c"), "nfl"))  # quarantined
            db.commit()
        assert asyncio.run(runner.run_provider_jobs_once(factory)) == 1
        counts = _row_counts(client)
        assert counts["ProviderJob"] == 1 and counts["ProviderHealth"] == 1
        assert counts["AnalyticsValue"] == 1 and counts["ProviderIdLink"] == 1
        _assert_all_pinned_cases_match(client)
    finally:
        restore()


def test_pages_with_optional_provider_enabled_but_unconfigured(client, monkeypatch):
    import asyncio
    assert "nflverse_enabled" in type(settings).model_fields
    monkeypatch.setattr(settings, "nflverse_enabled", True)
    from src.jobs import runner
    assert asyncio.run(runner.run_provider_jobs_once(client.session_factory)) == 0
    _assert_all_pinned_cases_match(client)

