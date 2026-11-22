"""GET /live-odds routes (display only) and the reuse-then-Place budget proof. No network: the GET
tests fake get_live_quote; the reuse test runs the real live_quotes over a MockTransport.
"""
import asyncio
import contextlib
from datetime import datetime, timedelta

import httpx
import pytest

import main
from src.config import settings
from src.core.resilience import CircuitBreaker
from src.data import live_quotes
from src.data.live_quotes import LiveQuoteResult
from tests.test_live_fetch import FakeProvider, event
from tests.test_live_routes import (  # noqa: F401
    MULT, NOW, PREFIX, SPORTS, env, err, live_body, make_game, make_quote, post, put, rows,
)

REAL_GET_LIVE_QUOTE = live_quotes.get_live_quote  # captured before the env fixture fakes it


def get(e, sport="nfl", gid="g1"):
    return e.client.get(f"{PREFIX[sport]}/{gid}/live-odds")


@pytest.mark.parametrize("sport", SPORTS)
def test_get_live_odds_shapes(env, sport):
    put(env, sport, make_game())
    r = get(env, sport)
    assert r.status_code == 200
    assert "no-store" in r.headers["cache-control"]
    b = r.json()
    assert b["status"] == "available" and b["provider"] == "DraftKings" and b["fetched_at"].endswith("Z")
    assert b["home_ml_odds"] == -150 and b["spread"] == -3.5 and b["markets_off"] == []
    assert env.live.calls[0]["require_fresh"] is False  # display read


def test_get_live_odds_statuses(env):
    put(env, "nfl", make_game())
    env.live.quote = make_quote(
        home_ml_odds=None, away_ml_odds=None, spread=None, spread_home_odds=None,
        spread_away_odds=None, total=None, over_odds=None, under_odds=None)
    env.clock["now"] = NOW
    b = get(env).json()
    assert b["status"] == "closed" and b["home_ml_odds"] is None
    assert sorted(b["markets_off"]) == ["moneyline", "over_under", "spread"]

    env.clock["now"] = NOW + timedelta(minutes=5)
    env.live.quote = make_quote(spread=None, spread_home_odds=None, spread_away_odds=None)
    b = get(env).json()
    assert b["status"] == "available" and b["markets_off"] == ["spread"]

    env.clock["now"] = NOW + timedelta(minutes=10)
    env.live.result = LiveQuoteResult("not_offered", None, None, "no_line")
    assert get(env).json()["status"] == "not_offered"

    env.clock["now"] = NOW + timedelta(minutes=15)
    env.live.result = LiveQuoteResult("failed", None, None, "fetch_failed")
    r = get(env)
    assert r.status_code == 200 and r.json()["status"] == "failed"
    assert "no-store" in r.headers["cache-control"]


def test_get_live_odds_rate_limit(env):
    put(env, "nfl", make_game())
    put(env, "nfl", make_game(), gid="g2")
    assert get(env).status_code == 200
    assert env.live.count == 1
    r = get(env)
    assert r.status_code == 429 and err(r)["code"] == "live_rate_limited"
    assert err(r)["message"] == "Too many refreshes. Try again in a moment."
    assert env.live.count == 1  # a 429 costs no credits
    # a different game for the same user inside the interval is allowed
    assert get(env, gid="g2").status_code == 200
    assert env.live.count == 2
    # after the interval it is allowed again and fetches once
    env.clock["now"] = NOW + timedelta(seconds=41)
    assert get(env).status_code == 200
    assert env.live.count == 3


def test_get_live_odds_auth_and_pregame(env, monkeypatch):
    put(env, "nfl", make_game(state="pre"))
    r = get(env)
    assert r.status_code == 400 and err(r)["code"] == "not_live" and env.live.count == 0
    put(env, "nfl", make_game(state="post"))
    r = get(env)
    assert r.status_code == 400 and err(r)["code"] == "game_final" and env.live.count == 0
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    env.reads.clear()
    r = get(env)
    assert r.status_code == 401 and env.live.count == 0 and env.reads == []


def test_get_live_odds_fresh_state(env):
    put(env, "nfl", make_game(state="in"))
    env.fresh[("nfl", "g1")] = make_game(state="post")
    r = get(env)
    assert r.status_code == 400 and err(r)["code"] == "game_final"
    env.fresh[("nfl", "g1")] = RuntimeError("down")
    r = get(env)
    assert r.status_code == 200 and r.json()["status"] == "failed"
    for start in (None, "not-a-date"):
        env.fresh[("nfl", "g1")] = make_game(state="in", start=start)
        r = get(env)
        assert r.status_code == 400 and err(r)["code"] == "live_unavailable"
    assert env.live.count == 0
    assert all(rf for _, _, rf in env.reads)


def test_display_reuse_then_place_fetches_fresh(env, monkeypatch):
    """Two display reads of one sport share one upstream request; a Place never prices from them."""
    monkeypatch.setattr(main.live_quotes, "get_live_quote", REAL_GET_LIVE_QUOTE)
    s = live_quotes.settings
    monkeypatch.setattr(s, "odds_api_key", "test-key-not-real")
    monkeypatch.setattr(s, "live_odds_api_credit_cap_per_month", 250)
    monkeypatch.setattr(s, "live_display_reuse_seconds", 40)
    monkeypatch.setattr(s, "live_sports", "nfl,nba,mlb")
    monkeypatch.setattr(s, "live_source_order", "odds_api")
    monkeypatch.setattr(s, "live_espn_enabled", False)
    monkeypatch.setattr(s, "live_odds_api_bookmaker", "draftkings")
    monkeypatch.setattr(live_quotes, "live_odds_breaker", CircuitBreaker("live_route_test", 50, 60))
    monkeypatch.setattr(live_quotes, "_in_flight", {})
    monkeypatch.setattr(live_quotes, "_display_reuse", {})
    monkeypatch.setattr(live_quotes, "_paid_fetch_lock", asyncio.Lock())

    now = datetime.utcnow().replace(microsecond=0)
    env.clock["now"] = now
    provider = FakeProvider()

    def set_events(home_ml):
        provider.events = [
            event("Alpha Team", "Bravo Team", commence=now - timedelta(hours=1), ml=(home_ml, 130),
                  last_update=now),
            event("Charlie Team", "Delta Team", commence=now - timedelta(hours=1), last_update=now),
        ]

    set_events(-150)

    @contextlib.asynccontextmanager
    async def fake_client(*, timeout=5.0, provider="espn"):
        async with httpx.AsyncClient(transport=httpx.MockTransport(provider_ref.handler)) as client:
            yield client

    provider_ref = provider
    monkeypatch.setattr(live_quotes, "upstream_client", fake_client)

    def named(home, away):
        g = make_game(start=(now - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"))
        g["homeTeam"]["name"], g["awayTeam"]["name"] = home, away
        return g

    put(env, "nfl", named("Alpha Team", "Bravo Team"), gid="gA")
    put(env, "nfl", named("Charlie Team", "Delta Team"), gid="gB")

    ra, rb = get(env, gid="gA"), get(env, gid="gB")
    assert ra.status_code == 200 and rb.status_code == 200, (ra.text, rb.text)
    assert ra.json()["status"] == "available" and rb.json()["status"] == "available"
    assert len(provider.datas) == 1  # the second display read reused the first response

    set_events(-170)  # the line moves after the reused display read
    r = post(env, "nfl", live_body("moneyline", "HOM", -150), gid="gA")
    assert r.status_code == 409, r.text
    moved = err(r)["moved"][0]
    assert moved["old_odds"] == -150 and moved["new_odds"] == -170
    assert len(provider.datas) == 2  # Place made its own fetch

    r = post(env, "nfl", live_body("moneyline", "HOM", -170), gid="gA")
    assert r.status_code == 200, r.text
    assert len(provider.datas) == 3
    [p] = rows(env)
    assert p.payout_multiplier == pytest.approx(MULT(-170))
