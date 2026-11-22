"""Route tests for live straight picks (Phase 10, plan 04): D-03..D-09, fail-closed placement,
security, and the pregame regression. No network: `get_live_quote` and the ESPN reads are faked.

MLB live quotes in this file are SYNTHETIC: they follow the Odds API shape from the provider
docs, not a captured MLB in-play response (unverified until plan 10-10).
"""
import inspect
import re
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

import main
from src.config import settings
from src.core import parlay
from src.core.database import get_db
from src.data.live_quotes import LiveQuoteResult
from src.models import PlayerProp, Prediction, User
from tests._auth_helpers import make_session_token
from tests._pgdb import pg_engine

NOW = datetime(2026, 11, 3, 18, 0, 0)  # pinned naive UTC for main._live_now
KICKOFF = datetime(2026, 11, 3, 17, 0, 0)
PREFIX = {"nfl": "/games", "nba": "/nba/games", "mlb": "/mlb/games"}
SPORTS = ["nfl", "nba", "mlb"]
MULT = main.american_to_payout_multiplier


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def real_start(hours):
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%MZ")


def make_game(state="in", start="2026-11-03T17:00:00Z", **extra):
    """A game summary with abbreviations HOM / AWY. start=None omits startTime."""
    g = {
        "id": "g1", "name": "Away at Home",
        "homeTeam": {"abbreviation": "HOM", "name": "Home"},
        "awayTeam": {"abbreviation": "AWY", "name": "Away"},
    }
    if state is not None:
        g["status"] = {"state": state}
    if start is not None:
        g["startTime"] = start
    g.update(extra)
    return g


def make_quote(as_of=None, **over):
    """SYNTHETIC quote in the plan 10-02 contract; distinct price on every side."""
    t = as_of or NOW
    q = {
        "source": "the_odds_api", "provider": "DraftKings",
        "home_ml_odds": -150, "away_ml_odds": 130,
        "spread": -3.5, "spread_home_odds": -110, "spread_away_odds": -105,
        "total": 45.5, "over_odds": -112, "under_odds": -108,
        "fetched_at": NOW,
        "as_of": {"moneyline": t, "spread": t, "over_under": t},
    }
    q.update(over)
    return q


class FakeLive:
    """Stands in for live_quotes.get_live_quote and counts every call."""

    def __init__(self, order):
        self.calls = []
        self.order = order
        self.quote = make_quote()
        self.result = None  # overrides the ok result when set
        self.on_call = None

    async def __call__(self, sport, game_id, game, *, now=None, require_fresh=False):
        self.calls.append({"sport": sport, "game_id": game_id, "require_fresh": require_fresh})
        self.order.append("quote")
        if self.on_call:
            self.on_call()
        if self.result is not None:
            return self.result
        return LiveQuoteResult("ok", self.quote, self.quote["source"], None)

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
    e.live = FakeLive(e.order)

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
    monkeypatch.setattr(main.live_quotes, "get_live_quote", e.live)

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


def put(e, sport, game, gid="g1"):
    e.games[(sport, gid)] = game


def live_body(market="moneyline", pick="HOM", odds=-150, line=None, **extra):
    body = {"prediction_type": market, "pick": pick, "confidence": 0.5, "wager_amount": 10,
            "placement": "live", "shown_odds": odds, "shown_line": line}
    body.update(extra)
    return body


def post(e, sport, body, gid="g1"):
    return e.client.post(f"{PREFIX[sport]}/{gid}/predict", json=body)


def rows(e):
    db = e.Session()
    out = db.query(Prediction).all()
    db.close()
    return out


def picks_made(e):
    db = e.Session()
    user = db.query(User).first()
    n = main.get_or_create_bankroll(db, user).picks_made if user else 0
    db.close()
    return n


def err(r):
    return r.json()["error"]


def espn_odds(e, sport, gid="g1"):
    e.espn[(sport, gid)] = {
        "home_ml_odds": -150, "away_ml_odds": 130, "spread": -3.0, "spread_odds": -102,
        "spread_away_odds": -118, "total": 45.5, "over_odds": -105, "under_odds": -115,
    }


def pregame_body(market="moneyline", pick="HOM", odds=-150, line=None):
    return {"prediction_type": market, "pick": pick, "confidence": 0.5, "wager_amount": 10,
            "shown_odds": odds, "shown_line": line}


# ---- D-03: pregame never fetches live -----------------------------------------------------------

@pytest.mark.parametrize("sport", SPORTS)
def test_pregame_no_live_fetch(env, sport):
    put(env, sport, make_game(state="pre", start=real_start(3)))
    espn_odds(env, sport)
    r = post(env, sport, pregame_body())
    assert r.status_code == 200, r.text
    assert env.live.count == 0
    assert not any(rf for _, _, rf in env.reads)


@pytest.mark.parametrize("sport", SPORTS)
def test_final_game_refused(env, sport):
    put(env, sport, make_game(state="post"))
    r = post(env, sport, live_body())
    assert r.status_code == 400 and err(r)["code"] == "game_final"
    assert err(r)["message"] == "This game has ended."
    assert env.live.count == 0 and rows(env) == []


# ---- happy path, D-06, D-08 ---------------------------------------------------------------------

HAPPY = [
    ("moneyline", "HOM", None, -150, None, None),
    ("moneyline", "AWY", None, 130, None, None),
    ("spread", "HOM", -3.5, -110, -3.5, None),
    ("spread", "AWY", 3.5, -105, -3.5, None),
    ("over_under", "OVER", 45.5, -112, None, 45.5),
    ("over_under", "UNDER", 45.5, -108, None, 45.5),
]


@pytest.mark.parametrize("sport", SPORTS)
@pytest.mark.parametrize("market,pick,shown_line,shown_odds,line_spread,line_total", HAPPY)
def test_live_straight_happy_path(env, sport, market, pick, shown_line, shown_odds, line_spread, line_total):
    """Same helper and rule for NFL, NBA and MLB (MLB quotes are SYNTHETIC)."""
    put(env, sport, make_game())
    r = post(env, sport, live_body(market, pick, shown_odds, shown_line))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["placed_live"] is True and body["odds_provider"] == "DraftKings"
    assert body["odds_source"] == "the_odds_api"
    [p] = rows(env)
    assert p.payout_multiplier == pytest.approx(MULT(shown_odds))
    assert p.line_spread == line_spread and p.line_total == line_total
    assert p.game_start_time == KICKOFF  # kickoff, not placement time
    assert p.placed_live is True and p.odds_source == "the_odds_api" and p.odds_provider == "DraftKings"
    assert p.odds_as_of == NOW
    assert env.live.count == 1 and env.live.calls[0]["require_fresh"] is True
    assert picks_made(env) == 1


def test_multiple_live_bets_and_both_sides(env):
    """D-07: several live bets on one game, both sides of the spread, each priced on its own fetch."""
    put(env, "nfl", make_game())
    assert post(env, "nfl", live_body("spread", "HOM", -110, -3.5)).status_code == 200
    env.live.quote = make_quote(spread=-4.5, spread_home_odds=-120, spread_away_odds=100)
    assert post(env, "nfl", live_body("spread", "AWY", 100, 4.5)).status_code == 200
    env.live.quote = make_quote(spread=-5.5, spread_home_odds=-130, spread_away_odds=110)
    assert post(env, "nfl", live_body("spread", "HOM", -130, -5.5)).status_code == 200
    a, b, c = sorted(rows(env), key=lambda p: p.id)
    assert (a.line_spread, b.line_spread, c.line_spread) == (-3.5, -4.5, -5.5)
    assert a.payout_multiplier != b.payout_multiplier != c.payout_multiplier
    assert b.payout_multiplier == pytest.approx(MULT(100))
    assert env.live.count == 3


# ---- D-04 ---------------------------------------------------------------------------------------

def test_straight_moved_409(env):
    put(env, "nfl", make_game())
    r = post(env, "nfl", live_body("moneyline", "HOM", -140))
    assert r.status_code == 409
    e = err(r)
    assert e["code"] == "odds_moved" and e["message"] == "Odds changed. Review the new prices."
    m = e["moved"][0]
    assert m["new_odds"] == -150 and m["old_odds"] == -140 and "new_line" in m
    assert m["new_provider"] == "DraftKings" and m["new_fetched_at"].endswith("Z")
    assert rows(env) == [] and picks_made(env) == 0
    assert post(env, "nfl", live_body("moneyline", "HOM", -150)).status_code == 200
    assert env.live.count == 2


def test_moved_line_on_spread(env):
    put(env, "nfl", make_game())
    r = post(env, "nfl", live_body("spread", "AWY", -105, 2.5))
    assert r.status_code == 409
    assert err(r)["moved"][0]["new_line"] == 3.5  # away perspective of the home -3.5
    assert rows(env) == []


def test_server_prices(env):
    """Client values never price the bet: an injected payout field is ignored."""
    assert "payout_multiplier" not in main.PredictionCreate.model_fields
    put(env, "nfl", make_game())
    r = post(env, "nfl", live_body("moneyline", "HOM", -150, payout_multiplier=99, line_spread=7))
    assert r.status_code == 200
    [p] = rows(env)
    assert p.payout_multiplier == pytest.approx(MULT(-150)) and p.line_spread is None


# ---- D-05 ---------------------------------------------------------------------------------------

def _no_seconds(text):
    assert not re.search(r"\d+\s?s\b", text)


def test_closed_when_off(env):
    put(env, "nfl", make_game())
    env.live.quote = make_quote(home_ml_odds=None, away_ml_odds=None)
    r = post(env, "nfl", live_body())
    assert r.status_code == 400 and err(r)["code"] == "live_off"
    assert err(r)["message"] == "Betting is off for this market right now."
    _no_seconds(err(r)["message"])
    assert rows(env) == []
    # a different market on the same quote still works
    assert post(env, "nfl", live_body("spread", "HOM", -110, -3.5)).status_code == 200


def test_stale(env):
    put(env, "nfl", make_game())
    env.live.quote = make_quote(as_of=NOW - timedelta(seconds=120))
    r = post(env, "nfl", live_body())
    assert r.status_code == 400 and err(r)["code"] == "live_stale"
    assert err(r)["message"].startswith("This live line is out of date.")
    _no_seconds(err(r)["message"])
    assert rows(env) == [] and picks_made(env) == 0


@pytest.mark.parametrize("status,reason", [("not_offered", "no_line"), ("failed", "fetch_failed")])
def test_unavailable(env, status, reason):
    put(env, "nfl", make_game())
    env.live.result = LiveQuoteResult(status, None, None, reason)
    r = post(env, "nfl", live_body())
    assert r.status_code == 400 and err(r)["code"] == "live_unavailable"
    assert err(r)["message"] == "Live odds unavailable right now. Refresh to try again."
    _no_seconds(err(r)["message"])
    assert rows(env) == []


def test_no_clock_cutoff(env):
    put(env, "nfl", make_game(status={"state": "in", "period": 4, "displayClock": "0:42"}))
    assert post(env, "nfl", live_body()).status_code == 200


def test_stale_quote_limit_plus_one_refused(env):
    put(env, "nfl", make_game())
    env.live.quote = make_quote(as_of=NOW - timedelta(seconds=46))
    assert err(post(env, "nfl", live_body()))["code"] == "live_stale"
    assert rows(env) == []
    env.live.quote = make_quote(as_of=NOW - timedelta(seconds=44))
    assert post(env, "nfl", live_body()).status_code == 200


def test_clock_read_after_fetch(env):
    """A quote that was fresh when the fetch began is judged against the time it returned."""
    put(env, "nfl", make_game())
    env.live.on_call = lambda: env.clock.__setitem__("now", NOW + timedelta(seconds=46))
    r = post(env, "nfl", live_body())
    assert r.status_code == 400 and err(r)["code"] == "live_stale"
    assert rows(env) == []


# ---- D-08 ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("over", [
    {"spread": None}, {"spread_home_odds": None}, {"spread_away_odds": None},
])
def test_null_line_or_price_refused(env, over):
    put(env, "nfl", make_game())
    env.live.quote = make_quote(**over)
    r = post(env, "nfl", live_body("spread", "AWY", -105, 3.5))
    assert r.status_code == 400 and err(r)["code"] in ("live_off", "live_unavailable")
    assert rows(env) == []


def test_null_price_after_gate_is_live_unavailable(env, monkeypatch):
    """Defensive branch: if pricing still returns a null, the pick is refused, not stored."""
    put(env, "nfl", make_game())
    monkeypatch.setattr(main.live_odds, "live_price", lambda *a, **k: (None, None))
    r = post(env, "nfl", live_body("spread", "HOM", -110, -3.5))
    assert r.status_code == 400 and err(r)["code"] == "live_unavailable"
    assert rows(env) == []


def test_odds_required(env):
    put(env, "nfl", make_game())
    r = post(env, "nfl", live_body("moneyline", "HOM", None))
    assert r.status_code == 400 and err(r)["code"] == "odds_required"
    r = post(env, "nfl", live_body("spread", "HOM", -110, None))
    assert r.status_code == 400 and err(r)["code"] == "odds_required"
    assert env.live.count == 0 and rows(env) == []


@pytest.mark.parametrize("start", [None, "not-a-date"])
def test_live_place_missing_kickoff_refused(env, start):
    put(env, "nfl", make_game(start=start))
    r = post(env, "nfl", live_body())
    assert r.status_code == 400 and err(r)["code"] == "live_unavailable"
    assert env.live.count == 0 and rows(env) == []


# ---- fail-closed placement ----------------------------------------------------------------------

SHAPES = {
    "in_past": lambda: make_game(state="in", start=real_start(-1)),
    "in_no_start": lambda: make_game(state="in", start=None),
    "in_bad_start": lambda: make_game(state="in", start="garbage"),
}


@pytest.mark.parametrize("sport", SPORTS)
@pytest.mark.parametrize("placement", ["pregame", "bogus"])
@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_explicit_non_live_placement_on_live_game(env, sport, placement, shape):
    put(env, sport, SHAPES[shape]())
    body = pregame_body()
    body["placement"] = placement
    r = post(env, sport, body)
    assert r.status_code == 400 and err(r)["code"] == "pregame_closed"
    assert env.live.count == 0 and rows(env) == [] and picks_made(env) == 0
    assert not any(rf for _, _, rf in env.reads)


@pytest.mark.parametrize("sport", SPORTS)
def test_explicit_non_live_placement_on_final_game(env, sport):
    put(env, sport, make_game(state="post"))
    body = pregame_body()
    body["placement"] = "pregame"
    r = post(env, sport, body)
    assert r.status_code == 400 and err(r)["code"] == "game_final"


LEGACY = "Game has already started; picks cannot be made"


@pytest.mark.parametrize("sport", SPORTS)
@pytest.mark.parametrize("shape", ["past_no_state", "in_past", "in_no_start", "in_bad_start"])
def test_no_placement_started_game_keeps_legacy_error(env, sport, shape):
    games = dict(SHAPES, past_no_state=lambda: make_game(state=None, start=real_start(-1)))
    put(env, sport, games[shape]())
    r = post(env, sport, pregame_body())
    assert r.status_code == 400
    assert r.json()["error"] == LEGACY  # legacy string, not a structured code
    assert env.live.count == 0 and rows(env) == []
    assert not any(rf for _, _, rf in env.reads)


# ---- D-09 ---------------------------------------------------------------------------------------

def test_unsupported_market_on_live_game(env):
    put(env, "nfl", make_game())
    r = post(env, "nfl", live_body("player_prop", "HOM", -110))
    assert r.status_code == 400 and err(r)["code"] == "live_market_unsupported"
    assert env.live.count == 0 and env.reads == []


def test_sgp_routes_still_lock_started_games(env):
    for fn in (main.create_sgp_prediction, main.create_nba_sgp_prediction, main.create_mlb_sgp_prediction):
        assert "_assert_game_not_started" in inspect.getsource(fn)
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


# ---- security -----------------------------------------------------------------------------------

def test_auth_before_fetch(env, monkeypatch):
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    put(env, "nfl", make_game())
    r = post(env, "nfl", live_body())
    assert r.status_code == 401
    assert env.live.count == 0 and env.reads == []


def test_cross_origin_cookie_post_blocked_before_fetch(env, monkeypatch):
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    put(env, "nfl", make_game())
    db = env.Session()
    user = User(username="alice_1", email="alice@example.com", display_name="Alice")
    db.add(user)
    db.commit()
    token = make_session_token(db, user)
    db.close()
    env.client.cookies.set(settings.auth_cookie_name, token)
    r = env.client.post("/games/g1/predict", json=live_body(), headers={"Origin": "https://evil.example"})
    assert r.status_code == 403 and r.json()["code"] == "CSRF"
    assert env.live.count == 0 and rows(env) == []
    r = env.client.post("/games/g1/predict", json=live_body(), headers={"Origin": "http://testserver"})
    assert r.status_code == 200, r.text
    assert env.live.count == 1


def test_fresh_game_state_read_at_place(env):
    """The fresh read is the only game read, comes first, and decides the phase."""
    put(env, "nfl", make_game(state="in"))
    env.fresh[("nfl", "g1")] = make_game(state="in")
    assert post(env, "nfl", live_body()).status_code == 200
    assert env.reads == [("nfl", "g1", True)]  # one read, fresh, no cached read
    assert env.order == ["fresh_game", "bankroll", "quote"]
    assert env.live.calls[0]["require_fresh"] is True

    # cached pre, fresh in -> proceeds
    env.reads.clear(); env.order.clear()
    put(env, "nfl", make_game(state="pre"))
    assert post(env, "nfl", live_body()).status_code == 200
    # cached post, fresh in -> proceeds
    put(env, "nfl", make_game(state="post"))
    assert post(env, "nfl", live_body()).status_code == 200

    n = env.live.count
    # cached in, fresh post -> game_final
    put(env, "nfl", make_game(state="in"))
    env.fresh[("nfl", "g1")] = make_game(state="post")
    r = post(env, "nfl", live_body())
    assert r.status_code == 400 and err(r)["code"] == "game_final"
    # fresh pre -> live_unavailable
    env.fresh[("nfl", "g1")] = make_game(state="pre")
    r = post(env, "nfl", live_body())
    assert r.status_code == 400 and err(r)["code"] == "live_unavailable"
    # fresh read raises -> live_unavailable
    env.fresh[("nfl", "g1")] = RuntimeError("upstream down")
    r = post(env, "nfl", live_body())
    assert r.status_code == 400 and err(r)["code"] == "live_unavailable"
    assert env.live.count == n and len(rows(env)) == 3
    assert not any(not rf for _, _, rf in env.reads)


def test_fresh_read_applies_mlb_pickable(env):
    put(env, "mlb", make_game(state="in"))
    env.fresh[("mlb", "g1")] = make_game(state="in", isClubGame=False)
    r = post(env, "mlb", live_body())
    assert r.status_code == 400 and "not an MLB club game" in r.text
    assert env.live.count == 0 and rows(env) == []


def test_no_placement_cached_in_makes_no_fresh_read(env):
    put(env, "nfl", make_game(state="in"))
    r = post(env, "nfl", pregame_body())
    assert r.status_code == 400 and r.json()["error"] == LEGACY
    assert env.reads == [("nfl", "g1", False)]


def test_bankroll_before_fetch(env):
    put(env, "nfl", make_game())
    assert post(env, "nfl", live_body()).status_code == 200
    n = env.live.count
    db = env.Session()
    user = db.query(User).first()
    br = main.get_or_create_bankroll(db, user)
    br.current_balance = 0
    db.commit()
    db.close()
    r = post(env, "nfl", live_body())
    assert r.status_code == 400 and "Insufficient" in r.text
    assert env.live.count == n


# ---- pregame regression (a28de3e / f897b2c) -----------------------------------------------------

def test_pregame_away_spread_priced_at_away_price(env):
    put(env, "nfl", make_game(state="pre", start=real_start(3)))
    espn_odds(env, "nfl")
    away = env.client.post("/games/g1/predict", json=pregame_body("spread", "AWY", -118, 3.0))
    assert away.status_code == 200, away.text
    home = env.client.post("/games/g1/predict", json=pregame_body("spread", "HOM", -102, -3.0))
    assert home.status_code == 200, home.text
    a, h = sorted(rows(env), key=lambda p: p.id)
    assert a.payout_multiplier == pytest.approx(MULT(-118)) and a.line_spread == -3.0
    assert h.payout_multiplier == pytest.approx(MULT(-102))
    bad = env.client.post("/games/g1/predict", json=pregame_body("spread", "AWY", -102, 3.0))
    assert bad.status_code == 409
    assert err(bad)["code"] == "odds_moved" and err(bad)["moved"][0]["new_odds"] == -118
    assert parlay.current_leg_price(
        {"spread": -3.0, "spread_odds": -102, "spread_away_odds": -118}, "HOM", "AWY", "spread", "AWY"
    ) == (-3.0, -118)
    assert env.live.count == 0


def test_pregame_pick_without_shown_fields_unchanged(env):
    put(env, "nfl", make_game(state="pre", start=real_start(3)))
    espn_odds(env, "nfl")
    body = {"prediction_type": "moneyline", "pick": "HOM", "confidence": 0.5, "wager_amount": 10}
    r = env.client.post("/games/g1/predict", json=body)
    assert r.status_code == 400 and err(r)["code"] == "odds_required"
    assert rows(env) == [] and picks_made(env) == 0 and env.live.count == 0
