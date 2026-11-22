"""Route tests for live and mixed legs in POST /parlays (Phase 10, plan 05): D-02..D-10.

`create_parlay` calls `live_quotes.get_live_quotes` (plural), so the fake patches that. Tests that
count Odds API data requests use the real function over a fake upstream. MLB quotes in this file
are SYNTHETIC: they follow the Odds API shape from the provider docs, not a captured MLB in-play
response (unverified until plan 10-10). No test touches the network.
"""
import asyncio
import contextlib
import inspect
from datetime import datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

import main
from src.config import settings
from src.core import parlay
from src.core.database import get_db
from src.core.resilience import CircuitBreaker
from src.data import live_quotes
from src.data.live_quotes import LiveQuoteResult
from src.models import ParlayLeg, Prediction, User
from tests.test_live_fetch import FakeProvider, event
from tests.test_live_fetch import iso as fetch_iso
from tests.test_live_routes import (
    KICKOFF, LEGACY, NOW, err, espn_odds, iso, make_game, make_quote, put, real_start,
)
from tests._pgdb import pg_engine

REAL_GET_LIVE_QUOTES = live_quotes.get_live_quotes
SPORTS = ["nfl", "nba", "mlb"]


def dec(odds):
    return round(parlay.american_to_decimal(odds), 6)


class FakeLiveMany:
    """Stands in for live_quotes.get_live_quotes: takes (sport, games, *, now, require_fresh)."""

    def __init__(self, order):
        self.calls = []
        self.order = order
        self.quote = make_quote()
        self.by_game = {}  # (sport, game_id) -> quote override
        self.results = {}  # (sport, game_id) -> LiveQuoteResult override
        self.on_call = None

    async def __call__(self, sport, games, *, now=None, require_fresh=False):
        self.calls.append({"sport": sport, "game_ids": list(games), "require_fresh": require_fresh})
        self.order.append("quote")
        if self.on_call:
            self.on_call()
        out = {}
        for gid in games:
            if (sport, gid) in self.results:
                out[gid] = self.results[(sport, gid)]
            else:
                q = self.by_game.get((sport, gid), self.quote)
                out[gid] = LiveQuoteResult("ok", q, q["source"], None)
        return out

    @property
    def count(self):
        return len(self.calls)


class Env:
    pass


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

    e = Env()
    e.Session = Session
    e.games, e.fresh, e.reads, e.order, e.espn = {}, {}, [], [], {}
    e.clock = {"now": NOW}
    e.live = FakeLiveMany(e.order)

    def make_source(sport):
        async def fake(game_id, background=False, require_fresh=False):
            e.reads.append((sport, game_id, require_fresh))
            e.order.append("fresh_game" if require_fresh else "cached_game")
            key = (sport, game_id)
            if require_fresh and key in e.fresh:
                val = e.fresh[key]
                if isinstance(val, Exception):
                    raise val
                return val
            return e.games.get(key)
        return fake

    monkeypatch.setattr(main.data, "get_game_summary", make_source("nfl"))
    monkeypatch.setattr(main.nba_data, "get_game_summary", make_source("nba"))
    monkeypatch.setattr(main.mlb_data, "get_game_summary", make_source("mlb"))

    async def fake_espn(game_id, sport, **kwargs):
        return e.espn.get((sport, game_id))

    monkeypatch.setattr(main.odds_data, "fetch_espn_game_odds", fake_espn)
    monkeypatch.setattr(main.live_quotes, "get_live_quotes", e.live)

    real_bankroll = main._enforce_bankroll_or_raise

    def spy_bankroll(db, user):
        e.order.append("bankroll")
        return real_bankroll(db, user)

    monkeypatch.setattr(main, "_enforce_bankroll_or_raise", spy_bankroll)
    monkeypatch.setattr(main, "_live_now", lambda: e.clock["now"])
    monkeypatch.setattr(settings, "live_max_age_odds_api_seconds", 45)
    monkeypatch.setattr(settings, "live_clock_skew_tolerance_seconds", 5)
    monkeypatch.setattr(settings, "live_refresh_min_interval_seconds", 40)
    monkeypatch.setattr(main, "_live_odds_last_call", {})

    main.app.dependency_overrides[get_db] = override_db
    e.client = TestClient(main.app)
    yield e
    main.app.dependency_overrides.pop(get_db, None)


def pregame(e, sport="nfl", gid="p1", hours=3):
    """A pregame game with ESPN odds: home spread -3.0 @ -102, away @ -118."""
    put(e, sport, make_game(state="pre", start=real_start(hours)), gid=gid)
    espn_odds(e, sport, gid)


def livegame(e, sport="nfl", gid="g1", **kw):
    put(e, sport, make_game(state="in", **kw), gid=gid)


def L(sport, gid, market, pick, line, odds, placement="live"):
    out = {"sport": sport, "game_id": gid, "market": market, "pick": pick, "line": line, "odds": odds}
    if placement is not None:
        out["placement"] = placement
    return out


def place(e, legs, wager=10):
    return e.client.post("/parlays", json={"wager_amount": wager, "legs": legs})


def counts(e):
    db = e.Session()
    n = (db.query(Prediction).count(), db.query(ParlayLeg).count())
    db.close()
    return n


def legs_of(e):
    db = e.Session()
    rows = {(l.game_id, l.market): l for l in db.query(ParlayLeg).all()}
    db.close()
    return rows


def parlay_row(e):
    db = e.Session()
    p = db.query(Prediction).one()
    db.close()
    return p


def fresh_reads(e):
    return [r for r in e.reads if r[2]]


# ---- D-10 happy path ------------------------------------------------------------------------

def test_mixed_pregame_and_live_happy_path(env):
    pregame(env)
    livegame(env)
    legs = [
        L("nfl", "p1", "moneyline", "HOM", None, -150, placement=None),
        L("nfl", "g1", "spread", "AWY", 3.5, -105),
    ]
    r = place(env, legs)
    assert r.status_code == 200, r.text
    assert r.json()["placed_live"] is True
    pre, live = legs_of(env)[("p1", "moneyline")], legs_of(env)[("g1", "spread")]
    assert pre.placed_live is False and pre.odds_source is None
    assert pre.odds_provider is None and pre.odds_as_of is None
    assert live.placed_live is True and live.odds_source == "the_odds_api"
    assert live.odds_provider == "DraftKings" and live.odds_as_of == NOW
    assert live.odds_at_pick == -105 and live.line == -3.5  # home perspective
    assert live.game_start_time == KICKOFF
    p = parlay_row(env)
    assert p.placed_live is True and p.odds_source is None
    total = parlay.combined_decimal([("nfl:p1", dec(-150)), ("nfl:g1", dec(-105))])
    assert p.parlay_decimal_placed == total
    assert p.payout_multiplier == round(total - 1, 6)
    assert env.live.count == 1


def test_all_pregame_makes_no_live_fetch(env):
    pregame(env, gid="p1")
    pregame(env, "nba", "p2")
    r = place(env, [
        L("nfl", "p1", "moneyline", "HOM", None, -150, placement=None),
        L("nba", "p2", "over_under", "OVER", 45.5, -105, placement=None),
    ])
    assert r.status_code == 200, r.text
    assert env.live.count == 0 and fresh_reads(env) == []
    assert r.json()["placed_live"] is False
    p = parlay_row(env)
    assert p.placed_live is False
    assert all(l.placed_live is False for l in legs_of(env).values())


def test_pregame_parlay_away_spread_priced_at_away_price(env):
    """Regression for commit f897b2c: the away spread leg is priced at the away side's price."""
    pregame(env, gid="p1")
    pregame(env, "nba", "p2")
    r = place(env, [
        L("nfl", "p1", "spread", "AWY", 3.0, -118, placement=None),
        L("nba", "p2", "moneyline", "HOM", None, -150, placement=None),
    ])
    assert r.status_code == 200, r.text
    leg = legs_of(env)[("p1", "spread")]
    assert leg.odds_at_pick == -118 and leg.line == -3.0
    assert env.live.count == 0


# ---- one fetch per sport per request (W-5) ----------------------------------------------------

def test_one_live_fetch_per_sport_per_request(env):
    # two live legs on one game
    livegame(env)
    r = place(env, [
        L("nfl", "g1", "moneyline", "HOM", None, -150),
        L("nfl", "g1", "over_under", "OVER", 45.5, -112),
    ])
    assert r.status_code == 200, r.text
    assert env.live.count == 1
    assert env.live.calls[0] == {"sport": "nfl", "game_ids": ["g1"], "require_fresh": True}
    expected = parlay.combined_decimal([("nfl:g1", dec(-150)), ("nfl:g1", dec(-112))])
    assert parlay_row(env).parlay_decimal_placed == expected  # same-game haircut as pregame

    # two live games, same sport: still one call
    env.live.calls.clear()
    livegame(env, gid="g2")
    r = place(env, [L("nfl", "g1", "moneyline", "HOM", None, -150), L("nfl", "g2", "moneyline", "AWY", None, 130)])
    assert r.status_code == 200, r.text
    assert env.live.count == 1 and env.live.calls[0]["game_ids"] == ["g1", "g2"]

    # two sports: one call each, a second Place request makes its own calls
    env.live.calls.clear()
    livegame(env, "nba", "g1")
    legs = [L("nfl", "g1", "moneyline", "HOM", None, -150), L("nba", "g1", "moneyline", "HOM", None, -150)]
    assert place(env, legs).status_code == 200
    assert sorted(c["sport"] for c in env.live.calls) == ["nba", "nfl"]
    assert all(c["require_fresh"] for c in env.live.calls)
    assert place(env, legs).status_code == 200  # D-07: no uniqueness across parlays
    assert env.live.count == 4


@pytest.fixture
def real_fetch(monkeypatch, env):
    """The real get_live_quotes over a fake Odds API (SYNTHETIC events)."""
    s = live_quotes.settings
    monkeypatch.setattr(s, "odds_api_key", "k3y-test")
    monkeypatch.setattr(s, "live_odds_api_credit_cap_per_month", 250)
    monkeypatch.setattr(s, "live_display_reuse_seconds", 40)
    monkeypatch.setattr(s, "live_sports", "nfl,nba,mlb")
    monkeypatch.setattr(s, "live_source_order", "odds_api")
    monkeypatch.setattr(s, "live_espn_enabled", False)
    monkeypatch.setattr(s, "live_odds_api_bookmaker", "draftkings")
    monkeypatch.setattr(live_quotes, "live_odds_breaker", CircuitBreaker("live_parlay_test", 50, 60))
    monkeypatch.setattr(live_quotes, "_in_flight", {})
    monkeypatch.setattr(live_quotes, "_display_reuse", {})
    monkeypatch.setattr(live_quotes, "_paid_fetch_lock", asyncio.Lock())
    monkeypatch.setattr(main.live_quotes, "get_live_quotes", REAL_GET_LIVE_QUOTES)
    monkeypatch.setattr(main, "_live_now", live_quotes._utcnow)
    p = FakeProvider()
    p.used = "0"
    now = live_quotes._utcnow()
    p.events = [event(commence=now - timedelta(hours=1), last_update=now - timedelta(seconds=10))]

    @contextlib.asynccontextmanager
    async def fake_client(*, timeout=5.0, provider="espn"):
        async with httpx.AsyncClient(transport=httpx.MockTransport(p.handler)) as client:
            yield client

    monkeypatch.setattr(live_quotes, "upstream_client", fake_client)
    return p


def named(game):
    game["homeTeam"]["name"] = "Home Team"
    game["awayTeam"]["name"] = "Away Team"
    return game


def real_live(env, sport="nfl", gid="g1"):
    put(env, sport, named(make_game(state="in")), gid=gid)


def test_real_fetch_one_data_request_per_sport_per_request(env, real_fetch):
    real_live(env)
    real_live(env, gid="g2")
    real_live(env, "nba", "g1")
    # two live legs on one game
    r = place(env, [L("nfl", "g1", "moneyline", "HOM", None, -150), L("nfl", "g1", "over_under", "OVER", 45.5, -110)])
    assert r.status_code == 200, r.text
    assert len(real_fetch.datas) == 1
    # two live games in one sport
    r = place(env, [L("nfl", "g1", "moneyline", "HOM", None, -150), L("nfl", "g2", "moneyline", "HOM", None, -150)])
    assert r.status_code == 200, r.text
    assert len(real_fetch.datas) == 2  # a second Place request fetched on its own
    # two sports
    r = place(env, [L("nfl", "g1", "moneyline", "HOM", None, -150), L("nba", "g1", "moneyline", "HOM", None, -150)])
    assert r.status_code == 200, r.text
    assert len(real_fetch.datas) == 4
    # a display GET in between does not let the next Place reuse its response
    live_quotes._display_reuse.clear()
    g = env.client.get("/games/g1/live-odds")
    assert g.status_code == 200, g.text
    after_display = len(real_fetch.datas)
    assert after_display == 5
    r = place(env, [L("nfl", "g1", "moneyline", "HOM", None, -150), L("nfl", "g2", "moneyline", "AWY", None, 130)])
    assert r.status_code == 200, r.text
    assert len(real_fetch.datas) == after_display + 1
    assert all(req.url.params.get("bookmakers") == "draftkings" for req in real_fetch.datas)


def test_real_fetch_each_leg_gated_by_its_own_market_as_of(env, real_fetch):
    real_live(env)
    stale = live_quotes._utcnow() - timedelta(seconds=300)
    real_fetch.events[0]["bookmakers"][0]["markets"][1]["last_update"] = fetch_iso(stale)  # spreads
    ok = place(env, [L("nfl", "g1", "moneyline", "HOM", None, -150), L("nfl", "g1", "over_under", "OVER", 45.5, -110)])
    assert ok.status_code == 200, ok.text
    bad = place(env, [L("nfl", "g1", "moneyline", "AWY", None, 130), L("nfl", "g1", "spread", "HOM", -3.5, -110)])
    assert bad.status_code == 400 and err(bad)["code"] == "live_stale"
    assert counts(env) == (1, 2)


# ---- D-04 moved, stale, off, null --------------------------------------------------------------

def test_live_leg_moved_409(env):
    pregame(env)
    livegame(env)
    legs = [
        L("nfl", "p1", "moneyline", "HOM", None, -140, placement=None),  # server price is -150
        L("nfl", "g1", "spread", "AWY", 3.5, -110),  # server price is -105
    ]
    r = place(env, legs)
    assert r.status_code == 409, r.text
    moved = r.json()["error"]["moved"]
    assert err(r)["code"] == "odds_moved" and len(moved) == 2
    by_game = {m["game_id"]: m for m in moved}
    live_m = by_game["g1"]
    assert (live_m["old_odds"], live_m["new_odds"]) == (-110, -105)
    assert live_m["new_provider"] == "DraftKings"
    assert live_m["new_fetched_at"] == iso(NOW)
    assert "new_provider" not in by_game["p1"] and "new_fetched_at" not in by_game["p1"]
    assert counts(env) == (0, 0)
    legs[0]["odds"], legs[1]["odds"] = -150, -105
    assert place(env, legs).status_code == 200
    assert counts(env) == (1, 2)


def test_live_leg_moved_line_409(env):
    livegame(env)
    livegame(env, gid="g2")
    r = place(env, [L("nfl", "g1", "spread", "HOM", -4.5, -110), L("nfl", "g2", "moneyline", "HOM", None, -150)])
    assert r.status_code == 409
    [m] = r.json()["error"]["moved"]
    assert (m["old_line"], m["new_line"]) == (-4.5, -3.5)
    assert counts(env) == (0, 0)


@pytest.mark.parametrize("which,expected", [("stale", "live_stale"), ("off", "live_off")])
def test_live_leg_stale_or_off_refuses_whole_parlay(env, which, expected):
    livegame(env)
    if which == "stale":
        t = NOW - timedelta(seconds=120)
        env.live.quote["as_of"] = {"moneyline": NOW, "spread": t, "over_under": NOW}
    else:
        env.live.quote = make_quote(spread=None)
    r = place(env, [L("nfl", "g1", "moneyline", "HOM", None, -150), L("nfl", "g1", "spread", "HOM", -3.5, -110)])
    assert r.status_code == 400 and err(r)["code"] == expected
    assert counts(env) == (0, 0)


def test_stale_quote_limit_plus_one_refused(env):
    livegame(env)
    legs = [L("nfl", "g1", "moneyline", "HOM", None, -150), L("nfl", "g1", "over_under", "OVER", 45.5, -112)]
    old = NOW - timedelta(seconds=46)
    env.live.quote["as_of"] = {"moneyline": NOW, "spread": NOW, "over_under": old}
    r = place(env, legs)
    assert r.status_code == 400 and err(r)["code"] == "live_stale"
    assert counts(env) == (0, 0)
    env.live.quote["as_of"] = {"moneyline": NOW, "spread": NOW, "over_under": NOW - timedelta(seconds=44)}
    assert place(env, legs).status_code == 200

    # the clock is read AFTER the fetch returns: a quote fresh when fetched but 50 s old by then
    def advance():
        env.clock["now"] = NOW + timedelta(seconds=10)

    env.live.quote["as_of"] = {"moneyline": NOW, "spread": NOW, "over_under": NOW - timedelta(seconds=40)}
    env.live.on_call = advance
    r = place(env, legs)
    assert r.status_code == 400 and err(r)["code"] == "live_stale"
    assert counts(env) == (1, 2)


@pytest.mark.parametrize("over", [{"spread": None}, {"spread_away_odds": None}])
def test_null_line_or_price_refused(env, over):
    livegame(env)
    env.live.quote = make_quote(**over)
    r = place(env, [L("nfl", "g1", "moneyline", "HOM", None, -150), L("nfl", "g1", "spread", "AWY", 3.5, -105)])
    assert r.status_code == 400 and err(r)["code"] in ("live_off", "live_unavailable")
    assert counts(env) == (0, 0)


def test_null_price_from_live_price_is_live_unavailable(env, monkeypatch):
    livegame(env)
    monkeypatch.setattr(main.live_odds, "live_price", lambda *a, **k: (None, None))
    r = place(env, [L("nfl", "g1", "moneyline", "HOM", None, -150), L("nfl", "g1", "spread", "HOM", -3.5, -110)])
    assert r.status_code == 400 and err(r)["code"] == "live_unavailable"
    assert counts(env) == (0, 0)


@pytest.mark.parametrize("status", ["not_offered", "failed"])
def test_no_quote_is_live_unavailable(env, status):
    livegame(env)
    env.live.results[("nfl", "g1")] = LiveQuoteResult(status, None, None, "x")
    r = place(env, [L("nfl", "g1", "moneyline", "HOM", None, -150), L("nfl", "g1", "over_under", "OVER", 45.5, -112)])
    assert r.status_code == 400 and err(r)["code"] == "live_unavailable"
    assert counts(env) == (0, 0)


# ---- D-08 storage -------------------------------------------------------------------------------

def test_live_leg_home_perspective_line(env):
    """An AWAY spread leg shown as +15.5 is stored as -15.5; kickoff, not placement, is stored."""
    kickoff = datetime(2026, 11, 1, 17, 0, 0)
    put(env, "nfl", make_game(state="in", start="2026-11-01T17:00:00Z"), gid="g1")
    pregame(env)
    env.live.quote = make_quote(spread=-15.5, spread_home_odds=-110, spread_away_odds=-105)
    r = place(env, [
        L("nfl", "g1", "spread", "AWY", 15.5, -105),
        L("nfl", "p1", "moneyline", "HOM", None, -150, placement=None),
    ])
    assert r.status_code == 200, r.text
    db = env.Session()
    leg = db.query(ParlayLeg).filter_by(game_id="g1").one()
    created_at = db.query(Prediction).one().created_at
    db.close()
    assert leg.line == -15.5 and leg.odds_at_pick == -105
    assert leg.game_start_time == kickoff and leg.game_start_time < created_at
    # graded on the full-game final score against the stored home-perspective line
    assert parlay.leg_result("spread", "AWY", "HOM", "AWY", 24, 10, leg.line) == "won"  # home by 14
    assert parlay.leg_result("spread", "AWY", "HOM", "AWY", 30, 10, leg.line) == "lost"  # home by 20


# ---- cost ordering (W3) -------------------------------------------------------------------------

def _two_legs(env):
    pregame(env)
    livegame(env)
    return [
        L("nfl", "p1", "moneyline", "HOM", None, -150, placement=None),
        L("nfl", "g1", "moneyline", "HOM", None, -150),
    ]


def test_refused_before_fetch_spends_nothing(env):
    legs = _two_legs(env)

    r = place(env, legs, wager=1_000_000)
    assert r.status_code == 400 and "Stake is more than your balance" in r.text
    assert env.live.count == 0 and counts(env) == (0, 0)

    bad_live = [dict(legs[0]), {**legs[1], "pick": "ZZZ"}]
    assert place(env, bad_live).status_code == 400
    bad_pre = [{**legs[0], "pick": "ZZZ"}, dict(legs[1])]
    assert place(env, bad_pre).status_code == 400
    assert env.live.count == 0 and counts(env) == (0, 0)

    env.espn[("nfl", "p1")] = None  # ESPN odds missing for the pregame game
    r = place(env, legs)
    assert r.status_code == 400 and "Odds not available" in r.text
    assert env.live.count == 0 and counts(env) == (0, 0)

    # 4a: the pregame leg's market has no price -> refused before the paid fetch
    espn_odds(env, "nfl", "p1")
    env.espn[("nfl", "p1")]["spread_odds"] = None
    r = place(env, [
        L("nfl", "p1", "spread", "HOM", -3.0, -102, placement=None),
        L("nfl", "g1", "moneyline", "HOM", None, -150),
    ])
    assert r.status_code == 400 and "Odds not available" in r.text
    assert env.live.count == 0 and counts(env) == (0, 0)

    # B1: fresh 'in' with a missing startTime
    livegame(env, gid="g1", start=None)
    r = place(env, legs)
    assert r.status_code == 400 and err(r)["code"] == "live_unavailable"
    assert env.live.count == 0 and counts(env) == (0, 0)


def test_zero_balance_refused_before_fetch(env):
    pregame(env, gid="p1")
    pregame(env, "nba", "p2")
    first = [L("nfl", "p1", "moneyline", "HOM", None, -150, placement=None),
             L("nba", "p2", "moneyline", "HOM", None, -150, placement=None)]
    assert place(env, first).status_code == 200
    db = env.Session()
    br = main.get_or_create_bankroll(db, db.query(User).first())
    br.current_balance = 0
    db.commit()
    db.close()
    livegame(env)
    r = place(env, [first[0], L("nfl", "g1", "moneyline", "HOM", None, -150)])
    assert r.status_code == 400
    assert env.live.count == 0 and counts(env) == (1, 2)


def test_order_checks_before_fetch(env):
    legs = _two_legs(env)
    assert place(env, legs).status_code == 200
    order = env.order
    q = order.index("quote")
    assert "fresh_game" in order[:q] and "bankroll" in order[:q]
    assert order.count("quote") == 1


def test_auth_and_bankroll_before_fetch(env, monkeypatch):
    legs = _two_legs(env)
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    r = place(env, legs)
    assert r.status_code == 401
    assert env.live.count == 0 and env.reads == []
    assert counts(env) == (0, 0)


# ---- contradiction rule, limits -----------------------------------------------------------------

def test_contradiction_still_rejected(env):
    livegame(env)
    livegame(env, gid="g2")
    r = place(env, [L("nfl", "g1", "moneyline", "HOM", None, -150), L("nfl", "g1", "moneyline", "AWY", None, 130)])
    assert r.status_code == 400
    assert env.live.count == 0 and counts(env) == (0, 0)
    # D-07: two SEPARATE parlays holding opposite sides are both accepted
    a = [L("nfl", "g1", "moneyline", "HOM", None, -150), L("nfl", "g2", "moneyline", "HOM", None, -150)]
    b = [L("nfl", "g1", "moneyline", "AWY", None, 130), L("nfl", "g2", "moneyline", "HOM", None, -150)]
    assert place(env, a).status_code == 200
    assert place(env, b).status_code == 200
    assert counts(env) == (2, 4)


def test_leg_count_limits_unchanged(env):
    livegame(env)
    one = [L("nfl", "g1", "moneyline", "HOM", None, -150)]
    assert place(env, one).status_code == 400
    eleven = []
    for i in range(11):
        livegame(env, gid=f"x{i}")
        eleven.append(L("nfl", f"x{i}", "moneyline", "HOM", None, -150))
    assert place(env, eleven).status_code == 400
    assert env.live.count == 0 and counts(env) == (0, 0)


# ---- fail closed on placement (D-10) -------------------------------------------------------------

@pytest.mark.parametrize("placement", ["pregame", "bogus", ""])
def test_explicit_non_live_placement_on_live_game_is_pregame_closed(env, placement):
    pregame(env)
    livegame(env)
    r = place(env, [
        L("nfl", "p1", "moneyline", "HOM", None, -150, placement=None),
        L("nfl", "g1", "moneyline", "HOM", None, -150, placement=placement),
    ])
    assert r.status_code == 400 and err(r)["code"] == "pregame_closed"
    assert env.live.count == 0 and fresh_reads(env) == [] and counts(env) == (0, 0)


@pytest.mark.parametrize("start", ["2026-11-03T17:00:00Z", None, "not-a-date"])
def test_no_placement_on_live_game_keeps_legacy_error(env, start):
    pregame(env)
    livegame(env, start=start)
    r = place(env, [
        L("nfl", "p1", "moneyline", "HOM", None, -150, placement=None),
        L("nfl", "g1", "moneyline", "HOM", None, -150, placement=None),
    ])
    assert r.status_code == 400 and r.json()["error"] == LEGACY
    assert env.live.count == 0 and fresh_reads(env) == [] and counts(env) == (0, 0)


@pytest.mark.parametrize("other,check", [
    ("pregame", lambda r: err(r)["code"] == "pregame_closed"),
    ("bogus", lambda r: err(r)["code"] == "pregame_closed"),
    (None, lambda r: r.json()["error"] == LEGACY),
])
def test_live_game_leg_without_explicit_live_placement(env, other, check):
    livegame(env)
    r = place(env, [
        L("nfl", "g1", "moneyline", "HOM", None, -150),
        L("nfl", "g1", "over_under", "OVER", 45.5, -112, placement=other),
    ])
    assert r.status_code == 400 and check(r), r.text
    assert env.live.count == 0 and counts(env) == (0, 0)


def test_final_game_leg(env):
    pregame(env)
    put(env, "nfl", make_game(state="post"), gid="g1")
    legs = [L("nfl", "p1", "moneyline", "HOM", None, -150, placement=None),
            L("nfl", "g1", "moneyline", "HOM", None, -150)]
    r = place(env, legs)
    assert r.status_code == 400 and err(r)["code"] == "game_final"
    legs[1]["placement"] = "pregame"
    r = place(env, legs)
    assert r.status_code == 400 and err(r)["code"] == "game_final"
    assert env.live.count == 0 and counts(env) == (0, 0)


def test_fresh_game_state_read_for_live_legs(env):
    pregame(env)
    legs = [L("nfl", "p1", "moneyline", "HOM", None, -150, placement=None),
            L("nfl", "g1", "moneyline", "HOM", None, -150)]

    # cached 'pre', fresh 'in' -> accepted; the live game is read fresh only, before the quote
    put(env, "nfl", make_game(state="pre", start=real_start(2)), gid="g1")
    env.fresh[("nfl", "g1")] = make_game(state="in")
    assert place(env, legs).status_code == 200
    assert [r for r in env.reads if r[1] == "g1"] == [("nfl", "g1", True)]
    assert env.order.index("fresh_game") < env.order.index("quote")
    assert env.live.calls[0]["require_fresh"] is True

    n = env.live.count
    # cached 'in', fresh 'post' -> game_final
    put(env, "nfl", make_game(state="in"), gid="g1")
    env.fresh[("nfl", "g1")] = make_game(state="post")
    r = place(env, legs)
    assert r.status_code == 400 and err(r)["code"] == "game_final"
    # fresh 'pre' -> live_unavailable
    env.fresh[("nfl", "g1")] = make_game(state="pre")
    r = place(env, legs)
    assert r.status_code == 400 and err(r)["code"] == "live_unavailable"
    # fresh read raises -> live_unavailable
    env.fresh[("nfl", "g1")] = RuntimeError("upstream down")
    r = place(env, legs)
    assert r.status_code == 400 and err(r)["code"] == "live_unavailable"
    # fresh read returns nothing -> live_unavailable
    env.fresh[("nfl", "g1")] = None
    env.games.pop(("nfl", "g1"))
    r = place(env, legs)
    assert r.status_code == 400 and err(r)["code"] == "live_unavailable"
    assert env.live.count == n and counts(env) == (1, 2)

    # cached-live game WITHOUT a live-marked leg: no fresh read for the structured/legacy refusals
    env.reads.clear()
    put(env, "nfl", make_game(state="in"), gid="g1")
    env.fresh.clear()
    legs[1]["placement"] = "pregame"
    r = place(env, legs)
    assert r.status_code == 400 and err(r)["code"] == "pregame_closed"
    legs[1].pop("placement")
    r = place(env, legs)
    assert r.status_code == 400 and r.json()["error"] == LEGACY
    assert fresh_reads(env) == []


# ---- D-06 sports ----------------------------------------------------------------------------------

@pytest.mark.parametrize("sport", SPORTS)
def test_sports_parametrized(env, sport):
    """MLB quotes are SYNTHETIC (see module docstring)."""
    pregame(env, sport, "p1")
    livegame(env, sport, "g1")
    r = place(env, [
        L(sport, "p1", "over_under", "OVER", 45.5, -105, placement=None),
        L(sport, "g1", "spread", "HOM", -3.5, -110),
    ])
    assert r.status_code == 200, r.text
    assert env.live.calls[0]["sport"] == sport
    assert legs_of(env)[("g1", "spread")].placed_live is True


def test_mlb_live_leg_applies_pickable(env):
    pregame(env, "mlb", "p1")
    put(env, "mlb", make_game(state="in", isClubGame=False), gid="g1")
    r = place(env, [
        L("mlb", "p1", "moneyline", "HOM", None, -150, placement=None),
        L("mlb", "g1", "moneyline", "HOM", None, -150),
    ])
    assert r.status_code == 400 and "not an MLB club game" in r.text
    assert env.live.count == 0


# ---- D-09 -------------------------------------------------------------------------------------------

def test_sgp_routes_still_locked(env):
    for fn in (main.create_sgp_prediction, main.create_nba_sgp_prediction, main.create_mlb_sgp_prediction):
        assert "_assert_game_not_started" in inspect.getsource(fn)
        assert "live_quotes" not in inspect.getsource(fn)
    from src.models import PlayerProp

    put(env, "mlb", make_game(state=None, start=real_start(-1)), gid="m1")
    db = env.Session()
    ids = []
    for i in range(2):
        pr = PlayerProp(game_id="m1", sport="mlb", player_id=str(i), player_name=f"P{i}",
                        team="HOM", stat_type="batter_hits", line=0.5, price=-120)
        db.add(pr)
        db.commit()
        ids.append(pr.id)
    db.close()
    body = {"play_type": "power", "wager_amount": 10,
            "picks": [{"player_prop_id": i, "pick": "more"} for i in ids]}
    r = env.client.post("/mlb/games/m1/sgp", json=body)
    assert r.status_code == 400 and "already started" in r.text


def test_create_parlay_helpers_present():
    assert "_assert_game_not_started" in inspect.getsource(main._assert_leg_pregame)
    assert "_live_kickoff_or_raise" not in inspect.getsource(main._leg_phase)
