"""Read API shape tests for SGP predictions (legs, result, tiers, live values, job wiring)."""

from tests._pgdb import pg_engine
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

import main
from src.core import sgp
from src.core.database import get_db
from src.core.sgp_resolution import resolve_sgp_predictions
from src.ingest.parse_util import fold_name
from src.models import (Base, Game, GameOdds, Player, PlayerGameStat, PlayerProp, Prediction,
                        SGPPick)


def _start(hours):
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%MZ")


@pytest.fixture
def env(monkeypatch):
    engine = pg_engine()

    Session = sessionmaker(bind=engine, expire_on_commit=False)

    def override_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    games = {}

    def make_fake(sport):
        async def fake(game_id, **kwargs):
            return games.get((sport, game_id))
        return fake

    monkeypatch.setattr(main.data, "get_game_summary", make_fake("nfl"))
    monkeypatch.setattr(main.nba_data, "get_game_summary", make_fake("nba"))
    monkeypatch.setattr(main.mlb_data, "get_game_summary", make_fake("mlb"))

    async def fake_espn(game_id, sport, **kwargs):  # straight picks price from ESPN odds
        return {"home_ml_odds": -150, "away_ml_odds": 130, "spread": 1.5, "spread_odds": -110,
                "total": 200.5, "over_odds": -105, "under_odds": -115}

    monkeypatch.setattr(main.odds_data, "fetch_espn_game_odds", fake_espn)
    main.app.dependency_overrides[get_db] = override_db
    yield TestClient(main.app), Session, games
    main.app.dependency_overrides.pop(get_db, None)


def _game(gid, hours=3, state="pre"):
    return {"id": gid, "name": "A at B", "startTime": _start(hours), "seasonType": 2,
            "homeTeam": {"abbreviation": "B"}, "awayTeam": {"abbreviation": "A"},
            "status": {"state": state}}


def _props(Session, gid, sport, n, stat="player_points"):
    db = Session()
    ids = []
    for i in range(n):
        pr = PlayerProp(game_id=gid, sport=sport, player_id=str(500 + i), player_name=f"Pl{i} Smith",
                        team="A", stat_type=stat, line=10.5, price=-120)
        db.add(pr)
        db.commit()
        ids.append(pr.id)
    db.close()
    return ids


def _body(ids, play="flex", wager=100):
    return {"play_type": play, "wager_amount": wager,
            "picks": [{"player_prop_id": i, "pick": "more"} for i in ids]}


def _create(env, n=5, play="flex", gid="g1", sport="nba"):
    client, Session, games = env
    games[(sport, gid)] = _game(gid)
    ids = _props(Session, gid, sport, n)
    prefix = "" if sport == "nfl" else f"/{sport}"
    r = client.post(f"{prefix}/games/{gid}/sgp", json=_body(ids, play))
    assert r.status_code == 200, r.text
    return r.json()


def _make_final(Session, gid="g1", sport="nba", pts=None):
    """Mark the game final with box scores; pts[i] is points for leg i (None = no stat row)."""
    db = Session()
    start = datetime.utcnow() - timedelta(hours=10)
    g = Game(espn_id=gid, sport=sport, state="post", game_date=start,
             box_ingested_at=start + timedelta(hours=4))
    db.add(g)
    db.flush()
    for pred in db.query(Prediction).filter_by(game_id=gid):
        pred.game_start_time = start
    for leg in db.query(SGPPick).order_by(SGPPick.id):
        leg.player_espn_id = db.get(PlayerProp, leg.player_prop_id).player_id
    for i, v in enumerate(pts or []):
        pl = Player(espn_id=str(500 + i), sport=sport, name=f"Pl{i} Smith",
                    search_name=fold_name(f"Pl{i} Smith"))
        db.add(pl)
        db.flush()
        if v is not None:
            db.add(PlayerGameStat(player_id=pl.id, game_id=g.id, sport=sport, pts=v))
    db.commit()
    db.close()


def _resolve(Session):
    return asyncio.run(resolve_sgp_predictions(Session, now=datetime.utcnow()))


def test_pending_shape_and_tiers(env):
    client, _, _ = env
    created = _create(env)
    assert created["sgp_tiers"]
    p = client.get("/my-predictions").json()["predictions"][0]
    assert len(p["sgp_legs"]) == 5
    assert {l["leg_status"] for l in p["sgp_legs"]} == {"pending"}
    assert p["sgp_legs"][0]["stat_type"] == "player_points" and p["sgp_legs"][0]["line"] == 10.5
    assert p["sgp_result"] is None
    assert p["sgp_tiers"] == sgp.tier_preview("flex", 5, 100)


@pytest.mark.parametrize("pts,returned,profit,status", [
    ([20, 20, 20, 20, 1], 200, 100, "win"),
    ([20, 20, 20, 1, 1], 40, -60, "loss"),
])
def test_settled_flex(env, pts, returned, profit, status):
    client, Session, _ = env
    _create(env)
    _make_final(Session, pts=pts)
    assert _resolve(Session) == 1
    p = client.get("/my-predictions").json()["predictions"][0]
    r = p["sgp_result"]
    assert (r["status"], r["returned"], r["profit"]) == (status, returned, profit)
    assert r["total_legs"] == 5 and r["hits"] == sum(v > 10.5 for v in pts)
    legs = p["sgp_legs"]
    assert [l["leg_status"] for l in legs] == ["hit" if v > 10.5 else "miss" for v in pts]
    assert [l["actual_value"] for l in legs] == [float(v) for v in pts]


def test_refund_entry(env):
    client, Session, _ = env
    _create(env, n=3)
    _make_final(Session, pts=[20, 20, None])  # missing stat row -> void leg -> flex below 3 legs
    assert _resolve(Session) == 1
    p = client.get("/my-predictions").json()["predictions"][0]
    r = p["sgp_result"]
    assert r["status"] == "refund" and r["profit"] == 0 and r["returned"] == 100
    assert r["note"]
    assert "void" in {l["leg_status"] for l in p["sgp_legs"]}


def test_legacy_row_serializes_from_props(env):
    client, Session, _ = env
    db = Session()
    user = main.get_or_create_dev_user(db)
    pred = Prediction(game_id="gL", sport="nba", game_name="A @ B", prediction_type="sgp", pick="SGP",
                      play_type="power", wager_amount=50, created_at=datetime.utcnow())
    pred.users.append(user)
    db.add(pred)
    db.flush()
    pr = PlayerProp(game_id="gL", sport="nba", player_id="1", player_name="Old Guy",
                    team="A", stat_type="player_assists", line=4.5, price=-110)
    db.add(pr)
    db.flush()
    db.add(SGPPick(prediction_id=pred.id, player_prop_id=pr.id, pick="less"))
    db.add(SGPPick(prediction_id=pred.id, player_prop_id=pr.id, pick="more"))
    db.commit()
    db.close()
    p = client.get("/my-predictions").json()["predictions"][0]
    leg = p["sgp_legs"][0]
    assert (leg["player_name"], leg["stat_type"], leg["line"], leg["leg_status"]) == \
        ("Old Guy", "player_assists", 4.5, "pending")


def test_straight_pick_has_null_sgp_fields(env):
    client, Session, games = env
    games[("nba", "gs")] = _game("gs")
    db = Session()
    db.add(GameOdds(game_id="gs", sport="nba", home_ml_odds=-150, away_ml_odds=130, spread=1.5,
                    spread_odds=-110, total=200.5, over_odds=-105, under_odds=-115))
    db.commit()
    db.close()
    r = client.post("/nba/games/gs/predict", json={"prediction_type": "moneyline", "pick": "B",
                                                    "confidence": 50, "wager_amount": 10,
                                                    "shown_odds": -150})
    assert r.status_code == 200, r.text
    p = client.get("/my-predictions").json()["predictions"][0]
    assert p["sgp_legs"] is None and p["sgp_result"] is None and p["sgp_tiers"] is None


def _start_game_in_past(Session):
    db = Session()
    for p in db.query(Prediction):
        p.game_start_time = datetime.utcnow() - timedelta(hours=1)
    for leg in db.query(SGPPick).order_by(SGPPick.id):
        leg.player_espn_id = db.get(PlayerProp, leg.player_prop_id).player_id
    db.commit()
    db.close()


def _live_box():
    return {"teams": [{"team": "A", "categories": [{"name": "players", "athletes": [
        {"id": "500", "name": "Pl0 Smith", "stats": {"PTS": "7"}},
        {"id": "501", "name": "Pl1 Smith", "stats": {"PTS": "12"}},
    ]}]}]}


def test_live_values_for_in_progress_game(env, monkeypatch):
    client, Session, games = env
    _create(env, n=3, play="power")
    _start_game_in_past(Session)
    games[("nba", "g1")] = _game("g1", state="in")

    async def box(game_id):
        return _live_box()

    monkeypatch.setattr(main.nba_data, "get_boxscore", box)
    legs = client.get("/my-predictions").json()["predictions"][0]["sgp_legs"]
    assert [l["live_value"] for l in legs] == [7.0, 12.0, None]


def test_live_fetch_failure_yields_null_not_error(env, monkeypatch):
    client, Session, games = env
    _create(env, n=3, play="power")
    _start_game_in_past(Session)
    games[("nba", "g1")] = _game("g1", state="in")

    async def boom(game_id):
        raise RuntimeError("espn down")

    monkeypatch.setattr(main.nba_data, "get_boxscore", boom)
    r = client.get("/my-predictions")
    assert r.status_code == 200
    assert {l["live_value"] for l in r.json()["predictions"][0]["sgp_legs"]} == {None}


def test_live_skipped_when_game_not_in_progress(env, monkeypatch):
    client, Session, games = env
    _create(env, n=3, play="power")
    _start_game_in_past(Session)
    games[("nba", "g1")] = _game("g1", state="pre")

    async def box(game_id):
        raise AssertionError("boxscore must not be fetched")

    monkeypatch.setattr(main.nba_data, "get_boxscore", box)
    assert client.get("/my-predictions").status_code == 200


def test_admin_resolve_settles_sgp_and_counts(env, monkeypatch):
    import src.core.database as dbmod
    client, Session, _ = env
    _create(env, n=3, play="power")
    _make_final(Session, pts=[20, 20, 20])
    monkeypatch.setattr(dbmod, "SessionLocal", Session)
    seen = []

    async def stub_ingest(db, sport, espn_id):
        seen.append((sport, espn_id))

    monkeypatch.setattr(main, "_sgp_ingest_fn", stub_ingest)
    body = client.post(
        "/admin/resolve-predictions", headers={"X-Requested-With": "nfl-live"}).json()
    assert body["unresolved_before"] == 1 and body["unresolved_after"] == 0
    assert body["resolved_this_run"] == 1 and body["sgp_resolved_this_run"] == 1
    p = client.get("/my-predictions").json()["predictions"][0]
    assert p["sgp_result"]["status"] == "win" and p["sgp_result"]["profit"] == 400


def test_sgp_ingest_fn_noop_when_ingest_disabled(monkeypatch):
    monkeypatch.setattr(main.settings, "ingest_jobs_enabled", False)

    def no_client(*a, **k):
        raise AssertionError("client must not be built")

    import src.ingest.espn_client as ec
    monkeypatch.setattr(ec, "EspnIngestClient", no_client)
    assert asyncio.run(main._sgp_ingest_fn(None, "nba", "g1")) is None


def test_sgp_ingest_fn_swallows_client_failure(monkeypatch):
    monkeypatch.setattr(main.settings, "ingest_jobs_enabled", True)

    def bad_client(*a, **k):
        raise RuntimeError("no network")

    import src.ingest.espn_client as ec
    monkeypatch.setattr(ec, "EspnIngestClient", bad_client)
    assert asyncio.run(main._sgp_ingest_fn(None, "nba", "g1")) is None


def test_sgp_job_registered_with_single_instance_and_coalesce():
    from apscheduler.schedulers.asyncio import AsyncIOScheduler
    sched = AsyncIOScheduler()
    main._register_sgp_job(sched)
    job = sched.get_job("resolve_sgp_predictions")
    assert job is not None
    assert job.max_instances == 1 and job.coalesce is True
    assert job.func is main._run_sgp_resolution
