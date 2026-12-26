"""Tests for Phase 30 zero-spend fix, Gemini REST client, provider routing, and Analyst API."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

import main
import src.core.database as core_db
from src.api import analyst as analyst_api
from src.config import settings
from src.data import features
from src.llm import advice as llm_advice, gemini
from src.llm.context import build_game_analyst_context, build_prop_analyst_context
from src.models import (
    Game,
    GameOdds,
    GameOddsHistory,
    LLMAdviceCache,
    NflverseGame,
    Player,
    PlayerGameStat,
    PlayerProp,
    PlayerPropHistory,
    PlayerStatusSnapshot,
    ProviderBudgetLedger,
    User,
    WeatherForecast,
)
from src.providers.espn import transport as espn_transport
from tests._auth_helpers import make_session_token


SECRET_GEMINI_KEY = "AIza" + "Sy-TEST-SECRET-KEY-NEVER-LOG-9988"


@pytest.fixture(autouse=True)
def _reset_analyst_state(pg_db_engine, monkeypatch):
    from sqlalchemy.orm import sessionmaker

    analyst_api._COOLDOWN_CACHE.clear()
    features._form_cache.clear()
    features._roster_cache.clear()
    monkeypatch.setattr(core_db, "SessionLocal", sessionmaker(bind=pg_db_engine, expire_on_commit=False))
    monkeypatch.setattr(settings, "gemini_api_key", None)
    monkeypatch.setattr(settings, "llm_provider", "auto")
    monkeypatch.setattr(settings, "gemini_daily_call_cap", 250)
    monkeypatch.setattr(settings, "gemini_user_daily_cap", 15)


def _seed_nfl_game(db, espn_id: str = "401999111") -> None:
    now = datetime.now(timezone.utc)
    nv = NflverseGame(
        game_id="2026_05_BUF_KC",
        season=2026,
        season_type="REG",
        week=5,
        gameday=datetime(2026, 10, 11),
        kickoff_utc=now + timedelta(hours=6),
        home_team="KC",
        away_team="BUF",
        roof="outdoors",
        surface="grass",
        div_game=0,
        home_rest=7,
        away_rest=6,
        espn=espn_id,
    )
    past_kc = NflverseGame(
        game_id="2026_04_KC_LAC",
        season=2026,
        season_type="REG",
        week=4,
        gameday=datetime(2026, 10, 4),
        home_team="KC",
        away_team="LAC",
        home_score=28,
        away_score=20,
    )
    past_buf = NflverseGame(
        game_id="2026_04_BUF_MIA",
        season=2026,
        season_type="REG",
        week=4,
        gameday=datetime(2026, 10, 4),
        home_team="MIA",
        away_team="BUF",
        home_score=17,
        away_score=24,
    )
    odds = GameOdds(
        game_id=espn_id,
        sport="nfl",
        home_ml_odds=-145,
        away_ml_odds=125,
        spread=-2.5,
        spread_odds=-110,
        spread_away_odds=-110,
        total=48.5,
        over_odds=-110,
        under_odds=-110,
        source="DraftKings",
        fetched_at=datetime.utcnow() - timedelta(hours=2),  # intentionally stale (>1800s)
    )
    hist1 = GameOddsHistory(
        game_id=espn_id,
        sport="nfl",
        home_ml_odds=-135,
        away_ml_odds=115,
        spread=-1.5,
        total=47.5,
        content_hash="h1",
        fetched_at=datetime.utcnow() - timedelta(hours=12),
    )
    hist2 = GameOddsHistory(
        game_id=espn_id,
        sport="nfl",
        home_ml_odds=-145,
        away_ml_odds=125,
        spread=-2.5,
        total=48.5,
        content_hash="h2",
        fetched_at=datetime.utcnow() - timedelta(hours=2),
    )
    wx = WeatherForecast(
        game_id="2026_05_BUF_KC",
        stadium_id="KAN00",
        lead_label="T-3h",
        fetched_at=now - timedelta(hours=1),
        available_at=now - timedelta(hours=1),
        forecast_for=now + timedelta(hours=6),
        temp_f=54.0,
        wind_mph=14.5,
        precip_prob=15.0,
        source="open-meteo",
    )
    db.add_all([nv, past_kc, past_buf, odds, hist1, hist2, wx])
    db.commit()


def _seed_nba_game(db, espn_id: str = "401888222") -> None:
    g = Game(
        espn_id=espn_id,
        sport="nba",
        season=2026,
        season_type=2,
        game_date=datetime.utcnow() + timedelta(hours=4),
        home_team_id="2",
        home_team_abbr="BOS",
        away_team_id="13",
        away_team_abbr="LAL",
        state="pre",
        completed=False,
        venue="TD Garden",
    )
    past = Game(
        espn_id="401888001",
        sport="nba",
        season=2026,
        season_type=2,
        game_date=datetime.utcnow() - timedelta(days=2),
        home_team_id="2",
        home_team_abbr="BOS",
        away_team_id="18",
        away_team_abbr="NY",
        home_score=118,
        away_score=109,
        state="post",
        completed=True,
    )
    odds = GameOdds(
        game_id=espn_id,
        sport="nba",
        home_ml_odds=-190,
        away_ml_odds=160,
        spread=-4.5,
        spread_odds=-110,
        total=224.5,
        over_odds=-110,
        under_odds=-110,
        source="DraftKings",
        fetched_at=datetime.utcnow() - timedelta(hours=3),  # intentionally stale
    )
    db.add_all([g, past, odds])
    db.commit()


def _seed_prop(db, espn_id: str = "401999111", sport: str = "nfl") -> int:
    player = Player(espn_id="3139477", sport=sport, name="Patrick Mahomes", current_team_abbr="KC")
    db.add(player)
    db.flush()
    game = Game(
        espn_id="401000001",
        sport=sport,
        season=2026,
        season_type=2,
        game_date=datetime.utcnow() - timedelta(days=7),
        home_team_abbr="KC",
        away_team_abbr="DEN",
        state="post",
        completed=True,
    )
    db.add(game)
    db.flush()
    for i, yds in enumerate((285, 310, 260, 295, 240)):
        g_past = Game(
            espn_id=f"4010001{i}",
            sport=sport,
            season=2026,
            season_type=2,
            game_date=datetime.utcnow() - timedelta(days=7 * (i + 1)),
            home_team_abbr="KC",
            away_team_abbr="DEN",
            state="post",
            completed=True,
        )
        db.add(g_past)
        db.flush()
        db.add(
            PlayerGameStat(
                player_id=player.id,
                game_id=g_past.id,
                sport=sport,
                season=2026,
                game_date=g_past.game_date,
                pass_yds=yds,
                did_not_play=False,
            )
        )
    prop = PlayerProp(
        game_id=espn_id,
        sport=sport,
        player_id="3139477",
        player_name="Patrick Mahomes",
        team="KC",
        stat_type="player_pass_yds",
        line=265.5,
        price=-115,
        source="DraftKings",
    )
    db.add(prop)
    db.add(
        PlayerPropHistory(
            game_id=espn_id,
            sport=sport,
            player_id="3139477",
            player_name="Patrick Mahomes",
            team="KC",
            stat_type="player_pass_yds",
            line=262.5,
            price=-110,
            content_hash="ph1",
            fetched_at=datetime.utcnow() - timedelta(hours=6),
        )
    )
    db.add(
        PlayerPropHistory(
            game_id=espn_id,
            sport=sport,
            player_id="3139477",
            player_name="Patrick Mahomes",
            team="KC",
            stat_type="player_pass_yds",
            line=265.5,
            price=-115,
            content_hash="ph2",
            fetched_at=datetime.utcnow() - timedelta(hours=1),
        )
    )
    db.add(
        PlayerStatusSnapshot(
            snapshot_at=datetime.now(timezone.utc) - timedelta(hours=2),
            label="T-3h",
            game_id=espn_id,
            player_id=player.id,
            injury_status="Questionable",
            injury_detail="Ankle",
            team_abbr="KC",
            position_abbr="QB",
        )
    )
    db.commit()
    return int(prop.id)


# ---------------------------------------------------------------------------
# 1. Phase 30 zero-spend tests
# ---------------------------------------------------------------------------

def test_phase30_zero_spend_on_nfl_and_nba_advice_and_analyst(pg_session, monkeypatch):
    _seed_nfl_game(pg_session, "401999111")
    _seed_nba_game(pg_session, "401888222")
    _seed_prop(pg_session, "401999111", "nfl")

    forbidden_calls = []

    async def poison(*args, **kwargs):
        forbidden_calls.append((args, kwargs))
        raise AssertionError("External ESPN / Odds API call must NEVER happen on advice/analyst routes")

    monkeypatch.setattr(main, "_refresh_game_odds", poison)
    monkeypatch.setattr(main.odds_data, "fetch_game_odds", poison)
    monkeypatch.setattr(main.odds_data, "fetch_espn_game_odds", poison)
    monkeypatch.setattr(main.odds_data, "fetch_player_props", poison)
    monkeypatch.setattr(espn_transport, "get_json", poison)
    monkeypatch.setattr(main, "get_advice", lambda payload, base_url, model: "DB-only advice ok")

    async def fake_structured(*, system_instruction, user_prompt, response_schema, **kwargs):
        if "lean_side" in response_schema.get("properties", {}):
            return (
                {
                    "lean_side": "KC",
                    "spread_view": "KC -2.5 matches stored line.",
                    "total_view": "48.5 with 14.5 mph wind.",
                    "confidence": "medium",
                    "key_edges": ["KC +7d rest vs BUF +6d"],
                    "risk_flags": ["14.5 mph wind"],
                    "summary": "Slight lean KC -2.5 based on DB context.",
                },
                "gemini",
            )
        if "picks" in response_schema.get("properties", {}):
            return ({"picks": [], "summary": "Checked stored props."}, "gemini")
        return (
            {
                "answer": "KC is -2.5 with 14.5 mph wind.",
                "cited_prop_ids": [],
                "cited_metrics": ["spread=-2.5"],
                "confidence": "medium",
            },
            "gemini",
        )

    monkeypatch.setattr(analyst_api, "generate_structured_analysis", fake_structured)

    client = TestClient(main.app)

    # Legacy NFL & NBA advice routes
    r1 = client.post("/games/401999111/advice", json={"prediction_type": "moneyline", "pick": "KC"})
    assert r1.status_code == 200, r1.text
    assert r1.json()["advice"] == "DB-only advice ok"

    r2 = client.post("/nba/games/401888222/advice", json={"prediction_type": "moneyline", "pick": "BOS"})
    assert r2.status_code == 200, r2.text
    assert r2.json()["advice"] == "DB-only advice ok"

    # Analyst routes for both NFL and NBA
    for sport, gid in (("nfl", "401999111"), ("nba", "401888222")):
        rc = client.get(f"/analyst/games/{sport}/{gid}/cached")
        assert rc.status_code == 200, rc.text

        rg = client.post(f"/analyst/games/{sport}/{gid}")
        assert rg.status_code == 200, rg.text

        rp = client.post(f"/analyst/props/{sport}/{gid}", json={})
        assert rp.status_code == 200, rp.text

        ra = client.post("/analyst/ask", json={"sport": sport, "game_id": gid, "question": "Spread?"})
        assert ra.status_code == 200, ra.text

    assert forbidden_calls == []


# ---------------------------------------------------------------------------
# 2. Gemini mocked httpx client tests (headers, schema, errors, redaction)
# ---------------------------------------------------------------------------

def test_gemini_client_sends_key_header_schema_and_parses_json(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", SecretStr(SECRET_GEMINI_KEY))
    monkeypatch.setattr(settings, "gemini_model", "gemini-2.5-flash")

    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {"content": {"parts": [{"text": '```json\n{"lean_side":"KC","confidence":"high"}\n```'}]}}
                ]
            },
            request=request,
        )

    real_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        gemini.httpx,
        "AsyncClient",
        lambda **kw: real_async_client(transport=transport, **kw),
    )

    out = asyncio.run(
        gemini.generate_content(
            system_instruction="Be grounded.",
            user_prompt="Analyze KC.",
            response_schema={"type": "object", "properties": {"lean_side": {"type": "string"}}},
        )
    )
    assert out == {"lean_side": "KC", "confidence": "high"}
    assert captured["url"] == "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
    assert SECRET_GEMINI_KEY not in captured["url"]
    assert captured["headers"].get("x-goog-api-key") == SECRET_GEMINI_KEY
    cfg = captured["body"]["generationConfig"]
    assert cfg["temperature"] == 0.2
    assert cfg["maxOutputTokens"] == 700
    assert cfg["responseMimeType"] == "application/json"
    assert cfg["responseSchema"]["type"] == "object"


def test_gemini_client_errors_never_log_api_key(monkeypatch, caplog):
    monkeypatch.setattr(settings, "gemini_api_key", SecretStr(SECRET_GEMINI_KEY))
    caplog.set_level(logging.DEBUG)

    def handler_429(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            json={"error": {"message": f"Rate limit for x-goog-api-key: {SECRET_GEMINI_KEY}"}},
            request=request,
        )

    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(
        gemini.httpx,
        "AsyncClient",
        lambda **kw: real_async_client(transport=httpx.MockTransport(handler_429), **kw),
    )

    with pytest.raises(gemini.GeminiError) as exc_info:
        asyncio.run(gemini.generate_content(system_instruction="s", user_prompt="u"))
    assert exc_info.value.code == "gemini_rate_limited"
    assert SECRET_GEMINI_KEY not in str(exc_info.value)

    logged_text = "\n".join(r.getMessage() for r in caplog.records)
    assert SECRET_GEMINI_KEY not in logged_text

    # Timeout path
    def handler_timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout(f"timeout with {SECRET_GEMINI_KEY}", request=request)

    monkeypatch.setattr(
        gemini.httpx,
        "AsyncClient",
        lambda **kw: real_async_client(transport=httpx.MockTransport(handler_timeout), **kw),
    )
    with pytest.raises(gemini.GeminiError) as exc_timeout:
        asyncio.run(gemini.generate_content(system_instruction="s", user_prompt="u"))
    assert exc_timeout.value.code == "gemini_timeout"
    assert SECRET_GEMINI_KEY not in str(exc_timeout.value)
    assert SECRET_GEMINI_KEY not in "\n".join(r.getMessage() for r in caplog.records)


# ---------------------------------------------------------------------------
# 3. Provider routing (auto / gemini / ollama)
# ---------------------------------------------------------------------------

def test_provider_routing(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "auto")
    monkeypatch.setattr(settings, "gemini_api_key", None)
    assert llm_advice.resolve_provider() == "ollama"

    monkeypatch.setattr(settings, "gemini_api_key", SecretStr(SECRET_GEMINI_KEY))
    assert llm_advice.resolve_provider() == "gemini"

    monkeypatch.setattr(settings, "llm_provider", "ollama")
    assert llm_advice.resolve_provider() == "ollama"

    monkeypatch.setattr(settings, "llm_provider", "gemini")
    monkeypatch.setattr(settings, "gemini_api_key", None)
    assert llm_advice.resolve_provider() == "gemini"


# ---------------------------------------------------------------------------
# 4. Auth gating (anonymous GET /cached ok; POST routes require auth)
# ---------------------------------------------------------------------------

def test_analyst_and_advice_auth_gating(pg_session, monkeypatch):
    _seed_nfl_game(pg_session, "401999111")
    monkeypatch.setattr(settings, "auth_dev_bypass", False)

    client = TestClient(main.app)

    # Public read-only cache check stays accessible
    r_cached = client.get("/analyst/games/nfl/401999111/cached")
    assert r_cached.status_code == 200
    assert r_cached.json()["available"] is False

    # POST routes require authentication
    assert client.post("/analyst/games/nfl/401999111").status_code == 401
    assert client.post("/analyst/props/nfl/401999111", json={}).status_code == 401
    assert client.post("/analyst/ask", json={"sport": "nfl", "game_id": "401999111", "question": "Edge?"}).status_code == 401
    assert client.post("/games/401999111/advice", json={"prediction_type": "moneyline", "pick": "KC"}).status_code == 401
    assert client.post("/nba/games/401888222/advice", json={"prediction_type": "moneyline", "pick": "BOS"}).status_code == 401


# ---------------------------------------------------------------------------
# 5. PersistedCounterBudget cap enforcement + cache bypasses cap
# ---------------------------------------------------------------------------

def test_persisted_budget_user_and_global_caps(pg_session, monkeypatch):
    _seed_nfl_game(pg_session, "401999111")
    _seed_nba_game(pg_session, "401888222")

    monkeypatch.setattr(settings, "gemini_api_key", SecretStr(SECRET_GEMINI_KEY))
    monkeypatch.setattr(settings, "llm_provider", "gemini")
    monkeypatch.setattr(settings, "gemini_user_daily_cap", 2)
    monkeypatch.setattr(settings, "gemini_daily_call_cap", 3)

    llm_calls = 0

    async def fake_gen(**kwargs):
        nonlocal llm_calls
        llm_calls += 1
        if "answer" in kwargs["response_schema"]["properties"]:
            return (
                {
                    "answer": f"Answer #{llm_calls}",
                    "cited_prop_ids": [],
                    "cited_metrics": ["spread=-2.5"],
                    "confidence": "medium",
                },
                "gemini",
            )
        return (
            {
                "lean_side": "KC",
                "spread_view": "KC -2.5",
                "total_view": "48.5",
                "confidence": "medium",
                "key_edges": ["Rest edge"],
                "risk_flags": ["Wind"],
                "summary": "KC slight edge.",
            },
            "gemini",
        )

    monkeypatch.setattr(analyst_api, "generate_structured_analysis", fake_gen)

    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    user1 = User(username="analyst_u1", email="u1@test.local", oauth_provider="dev", oauth_id="u1")
    user2 = User(username="analyst_u2", email="u2@test.local", oauth_provider="dev", oauth_id="u2")
    pg_session.add_all([user1, user2])
    pg_session.commit()
    pg_session.refresh(user1)
    pg_session.refresh(user2)
    tok1 = make_session_token(pg_session, user1)
    tok2 = make_session_token(pg_session, user2)
    client_u1 = TestClient(main.app, headers={"Authorization": f"Bearer {tok1}"})
    client_u2 = TestClient(main.app, headers={"Authorization": f"Bearer {tok2}"})

    # 1st call -> hits LLM, uses 1/2 user cap
    r1 = client_u1.post("/analyst/games/nfl/401999111")
    assert r1.status_code == 200 and r1.json()["cached"] is False

    # Repeat call -> cache hit, does NOT call LLM or spend cap
    r1_cached = client_u1.post("/analyst/games/nfl/401999111")
    assert r1_cached.status_code == 200 and r1_cached.json()["cached"] is True
    assert llm_calls == 1

    # 2nd distinct uncached call -> hits LLM, uses 2/2 user cap
    r2 = client_u1.post("/analyst/ask", json={"sport": "nfl", "game_id": "401999111", "question": "Weather?"})
    assert r2.status_code == 200 and llm_calls == 2

    # 3rd distinct uncached call for u1 -> blocked by per-user cap (429)
    r3 = client_u1.post("/analyst/games/nba/401888222")
    assert r3.status_code == 429
    assert "Retry-After" in r3.headers

    # Different user u2 can still make 1 call (global cap 3 -> 2 used so far)
    r4 = client_u2.post("/analyst/games/nba/401888222")
    assert r4.status_code == 200 and llm_calls == 3

    # 4th global call by u2 -> blocked by global cap (429)
    r5 = client_u2.post("/analyst/ask", json={"sport": "nba", "game_id": "401888222", "question": "Total?"})
    assert r5.status_code == 429

    ledgers = pg_session.query(ProviderBudgetLedger).all()
    by_purpose = {row.purpose: row.units_used for row in ledgers}
    assert by_purpose["global"] == 3
    assert by_purpose[f"user:{user1.id}"] == 2
    assert by_purpose[f"user:{user2.id}"] == 1


# ---------------------------------------------------------------------------
# 6. Compact cache round-trip, context_hash invalidation, prop post-verification
# ---------------------------------------------------------------------------

def test_compact_cache_roundtrip_invalidation_and_prop_post_verification(pg_session, monkeypatch):
    _seed_nfl_game(pg_session, "401999111")
    prop_id = _seed_prop(pg_session, "401999111", "nfl")

    # Verify compact_json_for_cache never exceeds 1950 chars
    huge_payload = {
        "lean_side": "KC",
        "spread_view": "KC -2.5",
        "total_view": "48.5",
        "confidence": "high",
        "key_edges": ["E" * 200] * 4,
        "risk_flags": ["R" * 200] * 4,
        "summary": "S" * 1800,
    }
    compacted = analyst_api.compact_json_for_cache(huge_payload)
    assert len(compacted) <= 1950
    assert isinstance(json.loads(compacted), dict)

    async def fake_gen(*, response_schema, **kwargs):
        if "picks" in response_schema.get("properties", {}):
            return (
                {
                    "picks": [
                        {
                            "prop_id": prop_id,
                            "player_name": "Wrong Name Ignored",
                            "stat_type": "player_pass_yds",
                            "line": 999.0,  # Wrong line overridden by DB truth
                            "direction": "OVER",
                            "confidence": "high",
                            "rationale": "4 of last 5 games over 265.5 yds.",
                        },
                        {
                            "prop_id": 999999,  # Hallucinated prop_id -> MUST be dropped
                            "player_name": "Ghost Player",
                            "stat_type": "player_pass_yds",
                            "line": 100.0,
                            "direction": "OVER",
                            "confidence": "high",
                            "rationale": "Hallucinated.",
                        },
                        {
                            "prop_id": prop_id,
                            "player_name": "Patrick Mahomes",
                            "stat_type": "player_rush_yds",  # Mismatched stat_type -> dropped
                            "line": 20.5,
                            "direction": "OVER",
                            "confidence": "medium",
                            "rationale": "Wrong market.",
                        },
                    ],
                    "summary": "Mahomes passing yards over stands out.",
                },
                "gemini",
            )
        return (
            {
                "lean_side": "KC",
                "spread_view": "KC -2.5",
                "total_view": "48.5",
                "confidence": "medium",
                "key_edges": ["Rest edge +1d", "L5 1-0"],
                "risk_flags": ["14.5 mph wind"],
                "summary": "KC slight home edge.",
            },
            "gemini",
        )

    monkeypatch.setattr(analyst_api, "generate_structured_analysis", fake_gen)
    client = TestClient(main.app)

    # Generate game card + prop picks
    rg = client.post("/analyst/games/nfl/401999111")
    assert rg.status_code == 200
    assert rg.json()["cached"] is False

    rp = client.post("/analyst/props/nfl/401999111", json={})
    assert rp.status_code == 200
    picks = rp.json()["picks"]
    assert len(picks) == 1
    assert picks[0]["prop_id"] == prop_id
    assert picks[0]["player_name"] == "Patrick Mahomes"
    assert picks[0]["line"] == 265.5  # enforced from DB, not LLM's 999.0

    # Public /cached returns both game and props without spending LLM
    rc = client.get("/analyst/games/nfl/401999111/cached")
    assert rc.status_code == 200
    cached_data = rc.json()
    assert cached_data["available"] is True
    assert cached_data["game"]["cached"] is True
    assert cached_data["props"]["cached"] is True

    # Mutate stored line -> context_hash changes -> /cached invalidates cleanly
    odds_row = pg_session.query(GameOdds).filter_by(game_id="401999111", sport="nfl").first()
    odds_row.spread = -4.0
    pg_session.commit()

    rc_after = client.get("/analyst/games/nfl/401999111/cached")
    assert rc_after.status_code == 200
    assert rc_after.json()["game"] is None
