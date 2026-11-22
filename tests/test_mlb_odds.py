import pytest

import src.data.odds as odds
from src.core.resilience import CircuitBreaker
from src.data import features


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    monkeypatch.setattr(odds, "odds_circuit_breaker", CircuitBreaker("odds_mlb", 3, 60))
    for cache in (odds._odds_api_cache, odds._events_cache, odds._props_cache):
        cache._fresh.clear()
        cache._last_known.clear()
    monkeypatch.setattr(odds.settings, "odds_api_key", "test-key-12345")


def _event(eid, home, away, commence, spread_point=1.5, total=8.5):
    return {
        "id": eid, "home_team": home, "away_team": away, "commence_time": commence,
        "bookmakers": [{"key": "fd", "markets": [
            {"key": "h2h", "outcomes": [{"name": home, "price": -120}, {"name": away, "price": 100}]},
            {"key": "spreads", "outcomes": [
                {"name": home, "price": 150, "point": -spread_point},
                {"name": away, "price": -180, "point": spread_point}]},
            {"key": "totals", "outcomes": [
                {"name": "Over", "price": -110, "point": total},
                {"name": "Under", "price": -110, "point": total}]},
        ]}],
    }


class _Resp:
    def __init__(self, data):
        self._d = data

    def raise_for_status(self):
        return None

    def json(self):
        return self._d


class _Client:
    def __init__(self, data):
        self._d = data

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, *a, **k):
        return _Resp(self._d)


def _patch_events(monkeypatch, events):
    async def fake(sport, *, background=False):
        return events
    monkeypatch.setattr(odds, "_fetch_events", fake)
    monkeypatch.setattr(odds.httpx, "AsyncClient", lambda **kw: _Client(events))


def test_sport_key_and_registries():
    assert odds.SPORT_KEY_MAP["mlb"] == "baseball_mlb"
    assert odds._PLAYER_MARKETS["mlb"] == odds.settings.odds_api_player_markets_mlb
    assert odds._ESPN_URLS["mlb"][0] == odds.settings.espn_mlb_summary_url


def test_league_label():
    assert features._LEAGUE_LABELS["mlb"] == "MLB"


@pytest.mark.parametrize("espn", ["Athletics", "Oakland Athletics"])
def test_athletics_alias_matches(espn):
    ev = _event("e1", "Athletics", "Seattle Mariners", "2026-06-01T18:05:00Z")
    assert odds._match_event(espn, "Seattle Mariners", ev)
    ev2 = _event("e2", "Oakland Athletics", "Seattle Mariners", "2026-06-01T18:05:00Z")
    assert odds._match_event(espn, "Seattle Mariners", ev2)


@pytest.mark.parametrize("point", [1.5, 2.5])
async def test_run_line_point_flows_through(monkeypatch, point):
    _patch_events(monkeypatch, [_event("e1", "New York Yankees", "Boston Red Sox",
                                       "2026-06-01T18:05:00Z", spread_point=point, total=9.5)])
    r = await odds.fetch_game_odds("New York Yankees", "Boston Red Sox", "mlb")
    assert r["spread"] == -point
    assert r["total"] == 9.5


async def test_unknown_sport_returns_none():
    assert await odds.fetch_game_odds("A", "B", "hockey") is None


def test_pick_nearest_start_cases():
    c = [{"commence_time": "2026-06-01T18:05:00Z", "n": 1}, {"commence_time": "2026-06-01T23:05:00Z", "n": 2}]
    assert odds.pick_nearest_start(c, None)["n"] == 1
    assert odds.pick_nearest_start(c, "2026-06-01T22:00:00Z")["n"] == 2
    assert odds.pick_nearest_start(c, "2026-06-01T19:00:00+00:00")["n"] == 1
    assert odds.pick_nearest_start(c, "garbage")["n"] == 1
    bad = [{"commence_time": "nope", "n": 0}, {"commence_time": "2026-06-01T23:05:00Z", "n": 2}]
    assert odds.pick_nearest_start(bad, "2026-06-01T23:00:00Z")["n"] == 2
    assert odds.pick_nearest_start([], "2026-06-01T23:00:00Z") is None


async def test_doubleheader_start_time_selects_event(monkeypatch):
    evs = [
        _event("g1", "New York Yankees", "Boston Red Sox", "2026-06-01T18:05:00Z", total=7.5),
        _event("g2", "New York Yankees", "Boston Red Sox", "2026-06-01T23:05:00Z", total=9.5),
    ]
    _patch_events(monkeypatch, evs)
    args = ("New York Yankees", "Boston Red Sox", "mlb")
    assert (await odds.fetch_game_odds(*args, start_time="2026-06-01T18:10:00Z"))["total"] == 7.5
    assert (await odds.fetch_game_odds(*args, start_time="2026-06-01T23:00:00Z"))["total"] == 9.5
    assert (await odds.fetch_game_odds(*args))["total"] == 7.5


async def test_fetch_player_props_uses_nearest_event(monkeypatch):
    evs = [
        _event("g1", "New York Yankees", "Boston Red Sox", "2026-06-01T18:05:00Z"),
        _event("g2", "New York Yankees", "Boston Red Sox", "2026-06-01T23:05:00Z"),
    ]
    _patch_events(monkeypatch, evs)
    seen = []

    async def fake_props(event_id, sport, *, background=False):
        seen.append(event_id)
        return [{"player": "x"}]
    monkeypatch.setattr(odds, "_fetch_event_props", fake_props)
    await odds.fetch_player_props("New York Yankees", "Boston Red Sox", "mlb", start_time="2026-06-01T23:00:00Z")
    assert seen == ["g2"]


async def test_bulk_props_carry_commence_time(monkeypatch):
    evs = [
        _event("g1", "New York Yankees", "Boston Red Sox", "2026-06-01T18:05:00Z"),
        _event("g2", "New York Yankees", "Boston Red Sox", "2026-06-01T23:05:00Z"),
    ]
    _patch_events(monkeypatch, evs)

    async def fake_props(event_id, sport, *, background=False):
        return [{"player": event_id}]
    monkeypatch.setattr(odds, "_fetch_event_props", fake_props)
    items = await odds.fetch_all_player_props("mlb")
    by = {i["event_id"]: i["commence_time"] for i in items}
    assert by == {"g1": "2026-06-01T18:05:00Z", "g2": "2026-06-01T23:05:00Z"}
