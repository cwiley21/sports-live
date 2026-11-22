"""Fake-upstream tests for the live fetch layer (Phase 10, plan 03).

Every Odds API call goes through httpx.MockTransport; nothing touches the network. Every awaited
call is bounded by `run()` so a deadlock fails the test instead of hanging.
"""
import ast
import asyncio
import contextlib
import logging
import re
from datetime import datetime, timedelta

import httpx
import pytest

import src.core.resilience as resilience
import src.data.odds as odds
from src.core.resilience import CircuitBreaker
from src.data import live_quotes
from src.data.live_quotes import (
    LiveQuoteError,
    LiveQuoteResult,
    _live_team_key,
    assert_market_live,
    get_live_quote,
    get_live_quotes,
)

KEY = "k3y-SHOULD-never-leak-4410"
BASE = datetime(2026, 11, 3, 18, 0, 0)  # naive UTC
LAST_UPDATE = BASE - timedelta(seconds=10)
PAST = BASE - timedelta(hours=1)
FUTURE = BASE + timedelta(hours=3)
TIMEOUT = 10


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


async def run(coro, timeout=TIMEOUT):
    return await asyncio.wait_for(coro, timeout)


# ---- payload helpers ------------------------------------------------------------------------

def _market(key, outcomes, last_update=LAST_UPDATE):
    m = {"key": key, "outcomes": outcomes}
    if last_update is not None:
        m["last_update"] = iso(last_update)
    return m


def _book(home, away, key="draftkings", ml=(-150, 130), spread=(-3.5, -110, -110),
          total=(45.5, -110, -110), last_update=LAST_UPDATE):
    return {
        "key": key, "title": key.title(),
        "markets": [
            _market("h2h", [{"name": home, "price": ml[0]}, {"name": away, "price": ml[1]}], last_update),
            _market("spreads", [
                {"name": home, "price": spread[1], "point": spread[0]},
                {"name": away, "price": spread[2], "point": -spread[0]}], last_update),
            _market("totals", [
                {"name": "Over", "price": total[1], "point": total[0]},
                {"name": "Under", "price": total[2], "point": total[0]}], last_update),
        ],
    }


def event(home="Home Team", away="Away Team", commence=PAST, books=None, **kw):
    """SYNTHETIC Odds API event: shape follows the provider docs, not a captured response."""
    return {
        "id": f"evt-{home}-{away}", "home_team": home, "away_team": away,
        "commence_time": iso(commence) if isinstance(commence, datetime) else commence,
        "bookmakers": books if books is not None else [_book(home, away, **kw)],
    }


def game(home="Home Team", away="Away Team", start=PAST):
    return {"homeTeam": {"name": home}, "awayTeam": {"name": away}, "startTime": iso(start)}


class FakeProvider:
    """SYNTHETIC Odds API: /sports is the free probe, /sports/{key}/odds is the paid call."""

    def __init__(self):
        self.used = "0"  # header value; None = header absent
        self.probe_status = 200
        self.probe_exc = None
        self.data_status = 200
        self.data_exc = None
        self.events = [event()]
        self.data_body = None  # overrides events when not None
        self.gate = None
        self.requests = []
        self.counter = None  # stateful usage counter (lock test)
        self.sleeps = 0

    @property
    def probes(self):
        return [r for r in self.requests if not r.url.path.endswith("/odds")]

    @property
    def datas(self):
        return [r for r in self.requests if r.url.path.endswith("/odds")]

    async def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        for _ in range(self.sleeps):
            await asyncio.sleep(0)
        if not request.url.path.endswith("/odds"):
            if self.probe_exc is not None:
                raise self.probe_exc
            headers = {"x-requests-remaining": "300", "x-requests-last": "0"}
            used = str(self.counter) if self.counter is not None else self.used
            if used is not None:
                headers["x-requests-used"] = used
            return httpx.Response(self.probe_status, json=[], headers=headers, request=request)
        if self.gate is not None:
            await self.gate.wait()
        if self.data_exc is not None:
            raise self.data_exc
        if self.counter is not None:
            self.counter += 3
        body = self.data_body if self.data_body is not None else self.events
        return httpx.Response(self.data_status, json=body, request=request)


@pytest.fixture(autouse=True)
def env(monkeypatch):
    s = live_quotes.settings
    monkeypatch.setattr(s, "odds_api_key", KEY)
    monkeypatch.setattr(s, "live_odds_api_credit_cap_per_month", 250)
    monkeypatch.setattr(s, "live_display_reuse_seconds", 40)
    monkeypatch.setattr(s, "live_clock_skew_tolerance_seconds", 5)
    monkeypatch.setattr(s, "live_max_age_odds_api_seconds", 45)
    monkeypatch.setattr(s, "live_sports", "nfl,nba,mlb")
    monkeypatch.setattr(s, "live_source_order", "odds_api")
    monkeypatch.setattr(s, "live_espn_enabled", False)
    monkeypatch.setattr(s, "live_odds_api_bookmaker", "draftkings")
    monkeypatch.setattr(live_quotes, "live_odds_breaker", CircuitBreaker("live_test", 50, 60))
    monkeypatch.setattr(live_quotes, "_in_flight", {})
    monkeypatch.setattr(live_quotes, "_display_reuse", {})
    monkeypatch.setattr(live_quotes, "_paid_fetch_lock", asyncio.Lock())


@pytest.fixture
def provider(monkeypatch):
    p = FakeProvider()

    @contextlib.asynccontextmanager
    async def fake_client(*, timeout=5.0, provider="espn"):
        async with httpx.AsyncClient(transport=httpx.MockTransport(p.handler)) as client:
            yield client

    monkeypatch.setattr(live_quotes, "upstream_client", fake_client)
    return p


def _logged(caplog):
    out = []
    for r in caplog.records:
        out.append(r.getMessage())
        if r.exc_info:
            out.append(_chain_text(r.exc_info[1]))
    return "\n".join(out)


def _chain_text(exc):
    parts, seen = [], set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        parts.append(f"{exc!s}|{exc!r}")
        if isinstance(exc, httpx.HTTPStatusError):
            parts.append(str(exc.request.url))
            parts.append(str(exc.response.request.url))
        exc = exc.__cause__ or exc.__context__
    return "\n".join(parts)


# ---- Task 1: module surface and AST read-path check -----------------------------------------

def test_module_exposes_fetcher():
    assert callable(live_quotes._fetch_odds_api_sport)
    assert callable(live_quotes._quote_for_game)
    assert callable(live_quotes._live_team_key)
    assert isinstance(live_quotes.LIVE_TEAM_ALIASES, dict)


def test_live_breaker_is_dedicated():
    assert live_quotes.live_odds_breaker is not resilience.odds_circuit_breaker


FORBIDDEN = {
    "AsyncClient", "fetch_game_odds", "fetch_espn_game_odds", "_fetch_league_odds", "_match_event",
    "raw_scoreboards", "coalesce", "get_stale", "get_fresh", "_odds_api_cache", "_events_cache",
    "_espn_odds_cache", "_league_odds_cache", "_props_cache", "odds_circuit_breaker",
    "espn_circuit_breaker", "live_espn_breaker", "espn_live_policy", "_ESPN_URLS",
    "parse_espn_live_quote", "fetch_espn_live_quote", "pickcenter",
}


def _code_names(source):
    tree = ast.parse(source)
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                    and isinstance(body[0].value.value, str):
                docstrings.add(id(body[0].value))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, ast.alias):
            names.add(node.name)
            if node.asname:
                names.add(node.asname)
            names.update(node.name.split("."))
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                names.update(node.module.split("."))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
            names.add(node.value)
    return names


def test_live_module_avoids_shared_read_paths():
    with open(live_quotes.__file__, encoding="utf-8") as fh:
        found = _code_names(fh.read()) & FORBIDDEN
    assert not found, f"live module touches forbidden names: {found}"

    sample = '"""doc"""\nimport src.data.odds as odds\n\ndef f():\n    return odds.fetch_game_odds()\n'
    assert "fetch_game_odds" in _code_names(sample) & FORBIDDEN
    sneaky = 'def f():\n    return getattr(odds, "fetch_game_odds")\n'
    assert "fetch_game_odds" in _code_names(sneaky) & FORBIDDEN


def test_public_api_exists():
    for name in ("get_live_quotes", "get_live_quote", "assert_market_live", "LiveQuoteResult",
                 "LiveQuoteError", "limits_from_settings"):
        assert hasattr(live_quotes, name)
    assert isinstance(live_quotes._paid_fetch_lock, asyncio.Lock)
    assert not hasattr(live_quotes, "CreditBudget")


# ---- Task 3 tests ---------------------------------------------------------------------------

async def test_no_cache_no_stale(provider, monkeypatch):
    for cache in (odds._espn_odds_cache, odds._odds_api_cache):
        for fn in ("get_fresh", "get_stale"):
            monkeypatch.setattr(cache, fn, lambda *a, **k: (_ for _ in ()).throw(AssertionError("cache used")))
    r = await run(get_live_quote("nfl", "g1", game(), now=BASE, require_fresh=True))
    assert r.status == "ok"
    assert "nfl" in live_quotes._display_reuse

    provider.data_status = 500
    r = await run(get_live_quote("nfl", "g1", game(), now=BASE + timedelta(seconds=1), require_fresh=True))
    assert r.status == "failed" and r.quote is None
    assert "nfl" not in live_quotes._display_reuse

    provider.data_status = 200
    await run(get_live_quote("nfl", "g1", game(), now=BASE + timedelta(seconds=2), require_fresh=True))
    provider.data_status = 500
    r = await run(get_live_quote("nfl", "g1", game(), now=BASE + timedelta(seconds=100)))
    assert r.status == "failed" and r.quote is None
    assert "nfl" not in live_quotes._display_reuse


async def test_odds_api_pinned_bookmaker_and_last_update(provider):
    second_lu = LAST_UPDATE - timedelta(seconds=20)
    books = [_book("Home Team", "Away Team", key="fanduel", ml=(-900, 700)),
             _book("Home Team", "Away Team", key="draftkings", ml=(-150, 130), last_update=second_lu)]
    provider.events = [event(books=books), event("Pre A", "Pre B", commence=FUTURE)]
    r = await run(get_live_quote("nfl", "g1", game(), now=BASE, require_fresh=True))
    assert r.status == "ok" and r.source == "the_odds_api"
    assert r.quote["provider"] == "Draftkings"
    assert r.quote["home_ml_odds"] == -150
    assert r.quote["as_of"]["moneyline"] == second_lu
    assert r.quote["as_of"]["spread"] == second_lu
    assert r.quote["fetched_at"] == BASE
    assert "market_last_update" not in r.quote
    params = dict(provider.datas[0].url.params)
    assert params["bookmakers"] == "draftkings"
    assert params["markets"] == "h2h,spreads,totals"
    assert "regions" not in params


async def test_missing_market_last_update_is_stale(provider):
    bk = _book("Home Team", "Away Team")
    bk["markets"][0].pop("last_update")
    provider.events = [event(books=[bk])]
    r = await run(get_live_quote("nfl", "g1", game(), now=BASE, require_fresh=True))
    assert r.quote["as_of"]["moneyline"] is None
    with pytest.raises(LiveQuoteError) as info:
        assert_market_live(r.quote, "moneyline", BASE)
    assert info.value.code == "live_stale"
    assert_market_live(r.quote, "spread", BASE)


def test_assert_market_live_clock_skew(caplog):
    quote = {"source": "the_odds_api", "home_ml_odds": -150, "away_ml_odds": 130,
             "as_of": {"moneyline": BASE + timedelta(seconds=5)}}
    caplog.set_level(logging.DEBUG)
    assert_market_live(quote, "moneyline", BASE)
    rec = [r for r in caplog.records if "ahead of server clock" in r.getMessage()]
    assert len(rec) == 1 and rec[0].levelno == logging.INFO

    caplog.clear()
    quote["as_of"]["moneyline"] = BASE + timedelta(seconds=6)
    with pytest.raises(LiveQuoteError) as info:
        assert_market_live(quote, "moneyline", BASE)
    assert info.value.code == "live_stale"
    rec = [r for r in caplog.records if "ahead of server clock" in r.getMessage()]
    assert len(rec) == 1 and rec[0].levelno == logging.WARNING


@pytest.mark.parametrize("target", ["data", "probe"])
@pytest.mark.parametrize("fault", [401, 429, 500, "readerror"])
async def test_odds_api_key_never_logged(provider, monkeypatch, caplog, target, fault):
    breaker = CircuitBreaker("live_test_key", 50, 60)
    monkeypatch.setattr(live_quotes, "live_odds_breaker", breaker)
    caplog.set_level(logging.DEBUG)
    if fault == "readerror":
        exc = httpx.ReadError("boom")
        if target == "data":
            provider.data_exc = exc
        else:
            provider.probe_exc = exc
    elif target == "data":
        provider.data_status = fault
    else:
        provider.probe_status = fault
    r = await run(get_live_quote("nfl", "g1", game(), now=BASE, require_fresh=True))
    assert r.status == "failed"
    assert KEY not in _logged(caplog)
    if target == "probe":
        assert breaker._failures == 0
        assert not provider.datas
    elif fault != "readerror":
        assert breaker._failures == 1


async def test_odds_api_single_attempt(provider):
    provider.data_status = 500
    r = await run(get_live_quote("nfl", "g1", game(), now=BASE, require_fresh=True))
    assert r.status == "failed"
    assert len(provider.datas) == 1


async def test_odds_api_team_miss_fails_closed(provider, caplog):
    caplog.set_level(logging.DEBUG)
    provider.events = [event("Other Home", "Other Away")]
    r = await run(get_live_quote("nfl", "game-42", game(), now=BASE, require_fresh=True))
    assert (r.status, r.quote, r.reason) == ("not_offered", None, "team_unmatched")
    warn = [x for x in caplog.records if x.levelno == logging.WARNING and "game-42" in x.getMessage()]
    assert len(warn) == 1
    assert "Home Team" in warn[0].getMessage() and "Away Team" in warn[0].getMessage()


async def test_odds_api_pregame_event_not_live(provider):
    provider.events = [event(commence=FUTURE)]
    r = await run(get_live_quote("nfl", "g1", game(), now=BASE, require_fresh=True))
    assert (r.status, r.reason) == ("not_offered", "not_in_play")


async def test_ambiguous_match_fails_closed(provider):
    provider.events = [event(commence=PAST), event(commence=PAST)]
    r = await run(get_live_quote("mlb", "g1", game(start=PAST), now=BASE, require_fresh=True))
    assert (r.status, r.reason) == ("not_offered", "ambiguous_match")
    # a doubleheader resolves by nearest start time
    provider.events = [event(commence=PAST - timedelta(hours=4)), event(commence=PAST)]
    r = await run(get_live_quote("mlb", "g1", game(start=PAST), now=BASE, require_fresh=True))
    assert r.status == "ok"


async def test_pinned_bookmaker_absent_is_no_line(provider):
    provider.events = [event(books=[_book("Home Team", "Away Team", key="fanduel")])]
    r = await run(get_live_quote("nfl", "g1", game(), now=BASE, require_fresh=True))
    assert (r.status, r.reason) == ("not_offered", "no_line")


_ALIAS_ROWS = list(live_quotes.LIVE_TEAM_ALIASES.items())


@pytest.mark.parametrize("k,v", _ALIAS_ROWS)
def test_live_team_key_alias_rows(k, v):
    assert _live_team_key(k) == _live_team_key(v)


async def test_live_team_key_aliases(provider, monkeypatch):
    assert _live_team_key("LA Clippers") == _live_team_key("Los Angeles Clippers")
    assert _live_team_key("St. Louis Cardinals") == _live_team_key("st louis cardinals")
    assert _live_team_key("Montréal") == _live_team_key("Montreal")
    assert _live_team_key("Oakland Athletics") == _live_team_key("Athletics")
    assert _live_team_key(None) == ""

    provider.events = [event("Los Angeles Clippers", "Boston Celtics")]
    r = await run(get_live_quote("nba", "g1", game("LA Clippers", "Boston Celtics"), now=BASE, require_fresh=True))
    assert r.status == "ok"

    # the table drives the match
    provider.events = [event("Zed Synthetic Home", "Boston Celtics")]
    r = await run(get_live_quote("nba", "g1", game("ZSH", "Boston Celtics"), now=BASE, require_fresh=True))
    assert r.reason == "team_unmatched"
    monkeypatch.setattr(live_quotes, "LIVE_TEAM_ALIASES", {"zsh": "zedsynthetichome"})
    r = await run(get_live_quote("nba", "g1", game("ZSH", "Boston Celtics"), now=BASE, require_fresh=True))
    assert r.status == "ok"


@pytest.mark.parametrize("now_aware", [False, True])
@pytest.mark.parametrize("commence,expected", [
    ("2026-11-03T17:00:00Z", "ok"),
    ("2026-11-03T17:00:00+00:00", "ok"),
    ("2026-11-03T12:00:00-05:00", "ok"),       # 17:00 UTC
    ("2026-11-03T17:00:00", "ok"),             # naive: treated as UTC
    ("2026-11-03T20:00:00Z", "not_in_play"),
    ("2026-11-03T16:00:00-05:00", "not_in_play"),  # 21:00 UTC
    ("", "not_in_play"),
    ("garbage", "not_in_play"),
])
async def test_commence_time_aware_and_naive(provider, commence, expected, now_aware):
    from datetime import timezone
    provider.events = [event(commence=commence)]
    now = BASE.replace(tzinfo=timezone.utc) if now_aware else BASE
    r = await run(get_live_quote("nfl", "g1", game(), now=now, require_fresh=True))
    assert r.status == ("ok" if expected == "ok" else "not_offered")
    if expected != "ok":
        assert r.reason == expected


@pytest.mark.parametrize("enabled,order", [(True, "odds_api,espn"), (False, "odds_api")])
async def test_espn_settings_cannot_enable_espn(provider, monkeypatch, enabled, order):
    monkeypatch.setattr(live_quotes.settings, "live_espn_enabled", enabled)
    monkeypatch.setattr(live_quotes.settings, "live_source_order", order)

    async def go(now):
        return await run(get_live_quote("nfl", "g1", game(), now=now, require_fresh=True))

    provider.events = [event()]
    r = await go(BASE)
    assert r.status == "ok" and r.source != "espn"
    provider.events = [event("X", "Y")]
    assert (await go(BASE)).status == "not_offered"
    provider.data_status = 500
    assert (await go(BASE)).status == "failed"
    base = live_quotes.settings.odds_api_base_url
    assert provider.requests and all(str(q.url).startswith(base) for q in provider.requests)
    assert not any("espn" in str(q.url).lower() for q in provider.requests)


async def test_espn_only_order_makes_no_request(provider, monkeypatch):
    monkeypatch.setattr(live_quotes.settings, "live_espn_enabled", True)
    monkeypatch.setattr(live_quotes.settings, "live_source_order", "espn")
    r = await run(get_live_quote("nfl", "g1", game(), now=BASE, require_fresh=True))
    assert (r.status, r.reason) == ("not_offered", "no_source")
    assert provider.requests == []


async def test_old_line_is_ok_but_stale(provider):
    provider.events = [event(last_update=BASE - timedelta(minutes=5))]
    r = await run(get_live_quote("nfl", "g1", game(), now=BASE, require_fresh=True))
    assert r.status == "ok" and r.source == "the_odds_api"
    with pytest.raises(LiveQuoteError) as info:
        assert_market_live(r.quote, "moneyline", BASE)
    assert info.value.code == "live_stale"


@pytest.mark.parametrize("failure", ["500", "401", "429", "not_a_list", "quota", "breaker_open"])
async def test_failure_is_failed_not_not_offered(provider, monkeypatch, failure):
    if failure in ("500", "401", "429"):
        provider.data_status = int(failure)
    elif failure == "not_a_list":
        provider.data_body = {"message": "nope"}
    elif failure == "quota":
        provider.used = "999"
    else:
        tripped = CircuitBreaker("live_open", 1, 600)
        tripped.record_failure()
        monkeypatch.setattr(live_quotes, "live_odds_breaker", tripped)
    r = await run(get_live_quote("nfl", "g1", game(), now=BASE, require_fresh=True))
    assert (r.status, r.reason) == ("failed", "fetch_failed")


async def test_order_and_sport_settings(provider, monkeypatch):
    monkeypatch.setattr(live_quotes.settings, "live_source_order", "other")
    r = await run(get_live_quote("nfl", "g1", game(), now=BASE, require_fresh=True))
    assert (r.status, r.reason) == ("not_offered", "no_source")
    assert provider.requests == []
    monkeypatch.setattr(live_quotes.settings, "live_source_order", "odds_api")
    monkeypatch.setattr(live_quotes.settings, "live_sports", "nba")
    for sport in ("nfl", "mlb"):
        r = await run(get_live_quote(sport, "g1", game(), now=BASE, require_fresh=True))
        assert (r.status, r.reason) == ("not_offered", "sport_not_enabled")
    assert provider.requests == []


@pytest.mark.parametrize("sport", ["nfl", "nba", "mlb"])
async def test_same_rule_for_every_sport(provider, sport):
    r = await run(get_live_quote(sport, "g1", game(), now=BASE, require_fresh=True))
    assert r.status == "ok"
    assert len(provider.probes) == 1 and len(provider.datas) == 1
    assert odds.SPORT_KEY_MAP[sport] in provider.datas[0].url.path


async def test_live_failures_do_not_open_shared_breaker(provider, monkeypatch):
    live = CircuitBreaker("live_test_2", 2, 60)
    monkeypatch.setattr(live_quotes, "live_odds_breaker", live)
    provider.data_status = 500
    for i in range(2):
        r = await run(get_live_quote("nfl", "g1", game(), now=BASE + timedelta(seconds=i), require_fresh=True))
        assert r.status == "failed"
    assert live.is_open() is True
    assert resilience.odds_circuit_breaker.is_open() is False

    # reverse: opening the shared breaker does not stop live
    shared = CircuitBreaker("shared_test", 1, 600)
    shared.record_failure()
    monkeypatch.setattr(resilience, "odds_circuit_breaker", shared)
    monkeypatch.setattr(live_quotes, "live_odds_breaker", CircuitBreaker("live_test_3", 5, 60))
    provider.data_status = 200
    r = await run(get_live_quote("nfl", "g1", game(), now=BASE + timedelta(seconds=9), require_fresh=True))
    assert r.status == "ok"


async def test_probe_never_records_on_breaker(provider, monkeypatch):
    br = CircuitBreaker("live_spy", 2, 60)
    calls = []
    real_s, real_f = br.record_success, br.record_failure
    br.record_success = lambda: (calls.append("s"), real_s())[1]
    br.record_failure = lambda: (calls.append("f"), real_f())[1]
    monkeypatch.setattr(live_quotes, "live_odds_breaker", br)

    provider.used = "999"
    r = await run(get_live_quote("nfl", "g1", game(), now=BASE, require_fresh=True))
    assert r.status == "failed" and calls == [] and not provider.datas

    provider.used, provider.probe_status = "0", 500
    r = await run(get_live_quote("nfl", "g1", game(), now=BASE, require_fresh=True))
    assert r.status == "failed" and calls == []

    provider.probe_status = 200
    r = await run(get_live_quote("nfl", "g1", game(), now=BASE, require_fresh=True))
    assert r.status == "ok" and calls == ["s"]

    # a succeeding probe does not reset a failing paid call's count
    br2 = CircuitBreaker("live_spy2", 2, 60)
    monkeypatch.setattr(live_quotes, "live_odds_breaker", br2)
    provider.requests.clear()
    provider.data_status = 500
    for _ in range(2):
        await run(get_live_quote("nfl", "g1", game(), now=BASE, require_fresh=True))
    assert br2.is_open()
    provider.requests.clear()
    r = await run(get_live_quote("nfl", "g1", game(), now=BASE, require_fresh=True))
    assert r.status == "failed" and provider.requests == []


async def test_single_flight_joins_in_flight(provider, monkeypatch):
    monkeypatch.setattr(live_quotes.settings, "live_display_reuse_seconds", 0)
    provider.sleeps = 3
    a, b = await run(asyncio.gather(
        get_live_quote("nfl", "g1", game(), now=BASE),
        get_live_quote("nfl", "g1", game(), now=BASE),
    ))
    assert a.status == b.status == "ok"
    assert len(provider.datas) == 1
    await run(get_live_quote("nfl", "g1", game(), now=BASE + timedelta(seconds=1)))
    assert len(provider.datas) == 2


async def test_single_flight_cancel_one_waiter(provider, monkeypatch):
    monkeypatch.setattr(live_quotes.settings, "live_display_reuse_seconds", 0)
    provider.gate = asyncio.Event()
    t1 = asyncio.create_task(get_live_quote("nfl", "g1", game(), now=BASE))
    t2 = asyncio.create_task(get_live_quote("nfl", "g1", game(), now=BASE))
    for _ in range(20):
        await asyncio.sleep(0)
    t1.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await run(t1)
    provider.gate.set()
    r = await run(t2)
    assert r.status == "ok"
    assert len(provider.datas) == 1
    await asyncio.sleep(0)
    assert live_quotes._in_flight == {}


async def test_display_reuse_one_fetch_per_sport_window(provider, monkeypatch):
    names = [("HA", "AA"), ("HB", "AB"), ("HC", "AC")]
    provider.events = [event(h, a, ml=(-100 - i * 10, 120)) for i, (h, a) in enumerate(names)]
    results = []
    for i, off in enumerate((0, 20, 40)):
        h, a = names[i]
        results.append(await run(get_live_quote("nfl", f"g{i}", game(h, a), now=BASE + timedelta(seconds=off))))
    assert len(provider.probes) == 1 and len(provider.datas) == 1
    for i, r in enumerate(results):
        assert r.status == "ok"
        assert r.quote["home_ml_odds"] == -100 - i * 10
        assert r.quote["as_of"]["moneyline"] == LAST_UPDATE
        assert r.quote["fetched_at"] == BASE

    await run(get_live_quote("nfl", "g0", game("HA", "AA"), now=BASE + timedelta(seconds=41)))
    assert len(provider.datas) == 2

    await run(get_live_quote("nba", "g0", game("HA", "AA"), now=BASE + timedelta(seconds=42)))
    assert len(provider.datas) == 3

    monkeypatch.setattr(live_quotes.settings, "live_display_reuse_seconds", 0)
    for i in range(2):
        await run(get_live_quote("nfl", "g0", game("HA", "AA"), now=BASE + timedelta(seconds=50 + i)))
    assert len(provider.datas) == 5


async def test_place_never_uses_reused_response(provider):
    provider.events = [event(ml=(-150, 130))]
    r = await run(get_live_quote("nfl", "g1", game(), now=BASE))
    assert r.quote["home_ml_odds"] == -150
    provider.events = [event(ml=(-170, 150))]
    r = await run(get_live_quote("nfl", "g1", game(), now=BASE + timedelta(seconds=1), require_fresh=True))
    assert r.quote["home_ml_odds"] == -170
    assert len(provider.probes) == 2 and len(provider.datas) == 2
    r = await run(get_live_quote("nfl", "g1", game(), now=BASE + timedelta(seconds=2)))
    assert r.quote["home_ml_odds"] == -170
    assert len(provider.datas) == 2

    provider.data_status = 500
    r = await run(get_live_quote("nfl", "g1", game(), now=BASE + timedelta(seconds=3), require_fresh=True))
    assert r.status == "failed" and r.quote is None
    assert "nfl" not in live_quotes._display_reuse


async def test_get_live_quotes_one_request_per_sport(provider):
    provider.events = [event("HA", "AA", ml=(-110, -110)), event("HB", "AB", ml=(-200, 170))]
    games = {"a": game("HA", "AA"), "b": game("HB", "AB"), "c": game("HC", "AC")}
    out = await run(get_live_quotes("nfl", games, now=BASE, require_fresh=True))
    assert len(provider.datas) == 1
    assert out["a"].quote["home_ml_odds"] == -110
    assert out["b"].quote["home_ml_odds"] == -200
    assert out["a"].quote["as_of"]["spread"] == LAST_UPDATE
    assert (out["c"].status, out["c"].reason) == ("not_offered", "team_unmatched")
    await run(get_live_quotes("nfl", games, now=BASE, require_fresh=True))
    assert len(provider.datas) == 2


async def test_require_fresh_never_joins(provider):
    a, b = await run(asyncio.gather(
        get_live_quote("nfl", "g1", game(), now=BASE, require_fresh=True),
        get_live_quote("nfl", "g1", game(), now=BASE, require_fresh=True),
    ))
    assert a.status == b.status == "ok" and len(provider.datas) == 2

    provider.requests.clear()
    provider.gate = asyncio.Event()
    display = asyncio.create_task(get_live_quote("nfl", "g1", game(), now=BASE + timedelta(seconds=100)))
    for _ in range(20):
        await asyncio.sleep(0)
    fresh = asyncio.create_task(
        get_live_quote("nfl", "g1", game(), now=BASE + timedelta(seconds=100), require_fresh=True))
    for _ in range(20):
        await asyncio.sleep(0)
    provider.gate.set()
    await run(asyncio.gather(display, fresh))
    assert len(provider.datas) == 2


async def test_paid_fetch_lock_prevents_cap_overshoot(provider, monkeypatch):
    provider.counter = 244
    provider.sleeps = 3

    async def three():
        return await run(asyncio.gather(*[
            get_live_quote("nfl", "g1", game(), now=BASE, require_fresh=True) for _ in range(3)
        ]))

    out = await three()
    assert sorted(r.status for r in out) == ["failed", "ok", "ok"]
    assert len(provider.datas) == 2 and provider.counter == 250

    class NoLock:
        async def __aenter__(self):
            return None

        async def __aexit__(self, *exc):
            return False

    provider.counter, provider.requests = 244, []
    monkeypatch.setattr(live_quotes, "_paid_fetch_lock", NoLock())
    out = await three()
    assert len(provider.datas) == 3 and provider.counter == 253


async def test_live_read_ignores_seeded_shared_caches(provider, monkeypatch):
    from src.data import scoreboards
    seeded = {"events": [event(spread=(99.5, -110, -110))], "spread": 99.5}
    caches = [odds._espn_odds_cache, odds._odds_api_cache, odds._events_cache,
              odds._league_odds_cache, scoreboards.raw_scoreboards]
    for cache in caches:
        for k in ("nfl", "americanfootball_nfl", "x"):
            cache.store(k, seeded)

    def boom(*a, **k):
        raise AssertionError("shared cache or pregame fetcher touched")

    for fn in ("fetch_espn_game_odds", "fetch_game_odds", "_fetch_league_odds"):
        monkeypatch.setattr(odds, fn, boom)
    for cache in caches:
        monkeypatch.setattr(cache, "get_fresh", boom)
        monkeypatch.setattr(cache, "get_stale", boom)
    r = await run(get_live_quote("nfl", "g1", game(), now=BASE, require_fresh=True))
    assert r.status == "ok"
    assert r.quote["spread"] == -3.5 and r.quote["spread"] != 99.5


async def test_quota_cap_uses_provider_usage_not_a_counter(provider):
    async def call(used, i):
        provider.used = used
        before = len(provider.datas)
        r = await run(get_live_quote("nfl", "g1", game(), now=BASE + timedelta(seconds=i), require_fresh=True))
        return r.status, len(provider.datas) - before

    assert await call("248", 0) == ("failed", 0)
    assert await call("247", 1) == ("ok", 1)
    assert await call("100", 2) == ("ok", 1)
    assert await call("12.0", 3) == ("ok", 1)
    assert await call("248", 4) == ("failed", 0)  # verdict follows the header, no counter
    for i in range(5, 8):
        assert await call("100", i) == ("ok", 1)


@pytest.mark.parametrize("header", [None, "", "abc", "-5", "nan", "inf", "1e9"])
async def test_quota_cap_fails_closed_on_unusable_header(provider, header):
    provider.used = header
    r = await run(get_live_quote("nfl", "g1", game(), now=BASE, require_fresh=True))
    assert r.status == "failed"
    assert len(provider.probes) == 1 and len(provider.datas) == 0


@pytest.mark.parametrize("fault", [401, 500, "connect"])
async def test_quota_cap_fails_closed_on_probe_failure(provider, fault):
    if fault == "connect":
        provider.probe_exc = httpx.ConnectError("down")
    else:
        provider.probe_status = fault
    r = await run(get_live_quote("nfl", "g1", game(), now=BASE, require_fresh=True))
    assert r.status == "failed" and len(provider.datas) == 0


async def test_open_live_breaker_makes_no_request(provider, monkeypatch):
    tripped = CircuitBreaker("live_open", 1, 600)
    tripped.record_failure()
    monkeypatch.setattr(live_quotes, "live_odds_breaker", tripped)
    r = await run(get_live_quote("nfl", "g1", game(), now=BASE, require_fresh=True))
    assert r.status == "failed" and provider.requests == []


@pytest.mark.parametrize("cap", [0, -1])
async def test_quota_cap_zero_or_below_refuses(provider, monkeypatch, cap):
    monkeypatch.setattr(live_quotes.settings, "live_odds_api_credit_cap_per_month", cap)
    r = await run(get_live_quote("nfl", "g1", game(), now=BASE, require_fresh=True))
    assert r.status == "failed" and provider.requests == []


def test_parse_requests_used():
    p = live_quotes._parse_requests_used
    assert p("12") == 12.0 and p("12.0") == 12.0 and p(" 7 ") == 7.0
    for bad in (None, "", "abc", "-5", "nan", "inf", "1e9", "1,5"):
        assert p(bad) is None


async def test_quota_refusal_never_affects_pregame(provider, monkeypatch):
    for header in ("999", None):
        provider.used = header
        for i in range(3):
            r = await run(get_live_quote("nfl", "g1", game(), now=BASE + timedelta(seconds=i), require_fresh=True))
            assert r.status == "failed"
    assert not provider.datas

    for cache in (odds._odds_api_cache, odds._league_odds_cache, odds._events_cache, odds._props_cache):
        cache._fresh.clear()
        cache._last_known.clear()
    monkeypatch.setattr(odds, "odds_circuit_breaker", CircuitBreaker("pregame_iso", 3, 60))
    pregame = []
    full_event = event(commence=FUTURE)
    full_event["id"] = "evt1"

    def handler(request: httpx.Request) -> httpx.Response:
        pregame.append(str(request.url))
        if "/events/" in request.url.path:
            return httpx.Response(200, json={"bookmakers": [{"key": "dk", "markets": [{
                "key": "player_pass_yds",
                "outcomes": [{"name": "Over", "description": "Some Player", "price": -110, "point": 250.5}],
            }]}]}, request=request)
        return httpx.Response(200, json=[full_event], request=request)

    @contextlib.asynccontextmanager
    async def pregame_client(*, timeout=5.0, provider="espn"):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            yield client

    monkeypatch.setattr(odds, "upstream_client", pregame_client)
    start = iso(FUTURE)
    lines = await run(odds.fetch_game_odds("Home Team", "Away Team", "nfl", start_time=start))
    assert lines
    props = await run(odds.fetch_player_props("Home Team", "Away Team", "nfl", start_time=start))
    assert props
    assert pregame
    assert odds.odds_circuit_breaker.is_open() is False
    assert resilience.odds_circuit_breaker.is_open() is False

    with open(odds.__file__, encoding="utf-8") as fh:
        source = fh.read()
    assert "live_odds_api_credit_cap" not in source and "live_quotes" not in source


def test_assert_market_live():
    quote = {"source": "the_odds_api", "home_ml_odds": -150, "away_ml_odds": 130,
             "spread": None, "spread_home_odds": None, "spread_away_odds": None,
             "as_of": {"moneyline": BASE - timedelta(seconds=30), "spread": None}}
    with pytest.raises(LiveQuoteError) as info:
        assert_market_live(quote, "spread", BASE)
    assert info.value.code == "live_off"
    assert_market_live(quote, "moneyline", BASE)  # 30 s old, limit 45
    live_quotes.settings.live_max_age_odds_api_seconds = 20
    try:
        with pytest.raises(LiveQuoteError) as info:
            assert_market_live(quote, "moneyline", BASE)
        assert info.value.code == "live_stale"
    finally:
        live_quotes.settings.live_max_age_odds_api_seconds = 45


def test_no_scheduler_or_timer_in_module():
    with open(live_quotes.__file__, encoding="utf-8") as fh:
        text = fh.read()
    assert not re.search(r"apscheduler|BackgroundScheduler|add_job|asyncio\.sleep", text)
