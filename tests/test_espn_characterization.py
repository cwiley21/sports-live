"""Request-shape pins for every ESPN upstream call site in src/data (ruling 12).

Each case runs the enclosing public entry point inside `upstream.http_pool()` with
src.core.upstream.httpx.AsyncClient bound to an httpx.MockTransport, and records (method, full
URL with sorted query, read timeout) at the transport. The expected table is written from the
CURRENT code and is the parity oracle for the later transport migration (11-16 / 11-17).

These tests do not patch any module's own `upstream_client` name, so they keep passing after
the calls move into the transport. Recording happens at the httpx transport level only.

Site count: 19 ESPN sites (baseline fact 4; the plan expected 18, quick-007 added
player_news.py). The Odds API sites (odds.py, 3 of them) are recorded separately and must stay
on pool `odds_api`.
"""
import contextlib
from urllib.parse import parse_qsl, urlparse

import httpx
import pytest

import src.data.features as features
import src.data.mlb as mlb
import src.data.nba as nba
import src.data.nfl as nfl
import src.data.odds as odds
import src.data.player_news as player_news
import src.data.scoreboards as scoreboards
from src.config import settings
from src.core import upstream
from src.core.resilience import CircuitBreaker

TIMEOUT = 5.0  # settings.upstream_timeout_seconds default, also upstream_client()'s default

NFL_SB = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard"
NFL_SUM = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/summary"
NBA_SUM = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary"
MLB_SUM = "https://site.api.espn.com/apis/site/v2/sports/baseball/mlb/summary"
SP = "https://site.api.espn.com/apis/site/v2/sports"
GL = "https://site.web.api.espn.com/apis/site/v2/sports"


class Recorder:
    def __init__(self):
        self.requests = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = urlparse(str(request.url))
        query = sorted((k, v) for k, v in parse_qsl(url.query) if k != "apiKey")
        full = f"{url.scheme}://{url.netloc}{url.path}"
        if query:
            full += "?" + "&".join(f"{k}={v}" for k, v in query)
        self.requests.append((request.method, full, request.extensions["timeout"]["read"]))
        return httpx.Response(200, json={})


@pytest.fixture()
def rec(monkeypatch):
    recorder = Recorder()
    original = httpx.AsyncClient
    monkeypatch.setattr(
        upstream.httpx, "AsyncClient",
        lambda **kw: original(transport=httpx.MockTransport(recorder.handler), **kw),
    )
    monkeypatch.setattr(settings, "odds_api_key", "fake-key-for-tests")
    for mod in (nfl, nba, mlb, odds, player_news):
        if hasattr(mod, "espn_circuit_breaker"):
            monkeypatch.setattr(mod, "espn_circuit_breaker", CircuitBreaker("char_" + mod.__name__, 50, 60))
    monkeypatch.setattr(odds, "odds_circuit_breaker", CircuitBreaker("char_odds", 50, 60))
    caches = [features._form_cache, features._roster_cache]
    for cache in caches:
        cache.clear()
    freshies = [features._form_last_known, features._roster_last_known, player_news._cache,
                odds._espn_odds_cache, odds._events_cache, odds._props_cache, odds._league_odds_cache,
                scoreboards.raw_scoreboards]
    for mod in (nfl, nba, mlb):
        freshies += [mod._scoreboard_cache, mod._live_summary_cache, mod._pregame_summary_cache]
    for cache in freshies:
        cache._fresh.clear()
        cache._last_known.clear()
    return recorder


G = "C1"  # game id used by every case


def _t(url):
    return [("GET", url, TIMEOUT)]


ESPN_CASES = [
    # (case id, async callable factory, expected requests)
    ("features.fetch_team_form", lambda: features.fetch_team_form("7", "nfl"),
     _t(f"{SP}/football/nfl/teams/7/schedule")),
    ("features.fetch_team_roster_summary", lambda: features.fetch_team_roster_summary("7", "nba"),
     _t(f"{SP}/basketball/nba/teams/7/roster")),
    ("mlb._fetch_summary_raw", lambda: mlb.get_game_summary(G, require_fresh=True),
     _t(f"{MLB_SUM}?event={G}")),
    ("mlb.get_player_gamelog", lambda: mlb.get_player_gamelog("55"),
     _t(f"{GL}/baseball/mlb/athletes/55/gamelog")),
    ("mlb.get_team_roster", lambda: mlb.get_team_roster("9"),
     _t(f"{SP}/baseball/mlb/teams/9/roster")),
    ("mlb.get_news", lambda: mlb.get_news(),
     _t(f"{SP}/baseball/mlb/news")),
    ("nba._fetch_summary_raw", lambda: nba.get_game_summary(G, require_fresh=True),
     _t(f"{NBA_SUM}?event={G}")),
    ("nba._get_previous_game_leaders", lambda: nba._get_previous_game_leaders.uncached("9", "AAA", None),
     _t(f"{SP}/basketball/nba/teams/9/schedule")),
    ("nba.get_player_gamelog", lambda: nba.get_player_gamelog("56"),
     _t(f"{GL}/basketball/nba/athletes/56/gamelog")),
    ("nba.get_team_roster", lambda: nba.get_team_roster("9"),
     _t(f"{SP}/basketball/nba/teams/9/roster")),
    ("nba.get_news", lambda: nba.get_news(),
     _t(f"{SP}/basketball/nba/news")),
    ("nfl._fetch_summary_raw", lambda: nfl.get_game_summary(G, require_fresh=True),
     _t(f"{NFL_SUM}?event={G}")),
    ("nfl._get_previous_game_leaders", lambda: nfl._get_previous_game_leaders.uncached("9", "AAA", None),
     _t(f"{SP}/football/nfl/teams/9/schedule")),
    ("nfl.get_player_gamelog", lambda: nfl.get_player_gamelog("57"),
     _t(f"{GL}/football/nfl/athletes/57/gamelog")),
    ("nfl.get_team_roster", lambda: nfl.get_team_roster("9"),
     _t(f"{SP}/football/nfl/teams/9/roster")),
    ("nfl.get_news", lambda: nfl.get_news(),
     _t(f"{SP}/football/nfl/news")),
    # scoreboard first (scoreboards site), then the summary fallback (odds.py ESPN site)
    ("odds.fetch_espn_game_odds", lambda: odds.fetch_espn_game_odds(G, "nfl"),
     [("GET", NFL_SB, TIMEOUT), ("GET", f"{NFL_SUM}?event={G}", TIMEOUT)]),
    ("scoreboards.fetch_scoreboard", lambda: scoreboards.fetch_scoreboard(NFL_SB, 3.0),
     [("GET", NFL_SB, 3.0)]),
    ("player_news.get_player_news", lambda: player_news.get_player_news("nfl", "P1"),
     _t("https://site.api.espn.com/apis/fantasy/v2/games/ffl/news/players?playerId=P1")),
]


def test_case_table_has_one_entry_per_espn_call_site():
    assert len(ESPN_CASES) == 19


@pytest.mark.parametrize("case_id, call, expected", ESPN_CASES, ids=[c[0] for c in ESPN_CASES])
async def test_espn_request_shape(rec, case_id, call, expected):
    async with upstream.http_pool():
        with contextlib.suppress(Exception):  # empty payloads may fail parsing; shape is recorded first
            await call()
        assert set(upstream._clients) == {"espn"}
    assert rec.requests == expected


async def test_nfl_summary_non_fresh_has_same_shape(rec):
    async with upstream.http_pool():
        with contextlib.suppress(Exception):
            await nfl.get_game_summary(G, require_fresh=False)
        assert set(upstream._clients) == {"espn"}
    assert rec.requests == _t(f"{NFL_SUM}?event={G}")


ODDS_BASE = "https://api.the-odds-api.com/v4"

ODDS_API_CASES = [
    ("odds._fetch_league_odds",
     lambda: odds._fetch_league_odds(f"{ODDS_BASE}/sports/americanfootball_nfl/odds",
                                     {"regions": "us", "markets": "h2h", "apiKey": "fake-key-for-tests"},
                                     odds.odds_live_policy()),
     f"{ODDS_BASE}/sports/americanfootball_nfl/odds?markets=h2h&regions=us"),
    ("odds._fetch_events", lambda: odds._fetch_events("nfl"),
     f"{ODDS_BASE}/sports/americanfootball_nfl/odds?markets=h2h&oddsFormat=american&regions=us"),
    ("odds._fetch_event_props", lambda: odds._fetch_event_props("EV1", "nfl"),
     None),  # URL checked by prefix below (market list comes from settings)
]


@pytest.mark.parametrize("case_id, call, url", ODDS_API_CASES, ids=[c[0] for c in ODDS_API_CASES])
async def test_odds_api_sites_use_the_odds_api_pool(rec, case_id, call, url):
    async with upstream.http_pool():
        with contextlib.suppress(Exception):
            await call()
        assert set(upstream._clients) == {"odds_api"}  # never the espn pool
    assert len(rec.requests) == 1
    method, got, timeout = rec.requests[0]
    assert method == "GET" and timeout == TIMEOUT
    if url is not None:
        assert got == url
    else:
        assert got.startswith(f"{ODDS_BASE}/sports/americanfootball_nfl/events/EV1/odds?")
