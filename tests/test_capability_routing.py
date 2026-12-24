"""Capability routing, ESPN ports and dispatch policy (11-04 Task 2)."""
import ast
import json
from pathlib import Path

import httpx
import pytest

import src.data.mlb as mlb
import src.data.nba as nba
import src.data.nfl as nfl
from src.config import settings
from src.core import upstream
from src.core.resilience import CircuitBreaker
from src.providers import base, capabilities, registry
from src.providers.base import (
    CapabilityUnavailable,
    ProviderRefused,
    FinalScore,
    ProviderSpec,
    ProviderTransientError,
)

FIX = Path(__file__).parent / "fixtures"
_REAL_CLIENT = httpx.AsyncClient
SPORTS = ("nfl", "nba", "mlb")
SEG = {"nfl": "football/nfl", "nba": "basketball/nba", "mlb": "baseball/mlb"}


def _load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def _scoreboard(sport):
    data = _load({"nfl": "espn_nfl_scoreboard.json", "nba": "espn_nba_scoreboard.json",
                  "mlb": "mlb/scoreboard_day.json"}[sport])
    if sport == "nba":  # fixture has only pre-game events; make the first one final
        data["events"][0]["status"]["type"]["state"] = "post"
    return data


SUMMARY = {"nfl": "espn_nfl_summary_final.json", "nba": "espn_nba_summary_final.json",
           "mlb": "mlb/summary_final_extras.json"}
ROSTER = {"nfl": "ingest/nfl_roster.json", "nba": "ingest/nba_roster.json", "mlb": "mlb/roster_team.json"}


def _handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    for sport, seg in SEG.items():
        if f"/{seg}/" not in path:
            continue
        if path.endswith("/scoreboard"):
            return httpx.Response(200, json=_scoreboard(sport))
        if path.endswith("/summary"):
            return httpx.Response(200, json=_load(SUMMARY[sport]))
        if path.endswith("/roster"):
            data = _load(ROSTER[sport])
            if sport == "nba":  # nba.get_team_roster expects grouped {"items": [...]} athletes
                data["athletes"] = [{"items": data["athletes"]}]
            return httpx.Response(200, json=data)
    return httpx.Response(404, json={})


@pytest.fixture()
def espn(monkeypatch):
    original = _REAL_CLIENT
    monkeypatch.setattr(upstream.httpx, "AsyncClient",
                        lambda **kw: original(transport=httpx.MockTransport(_handler), **kw))
    for mod in (nfl, nba, mlb):
        monkeypatch.setattr(mod, "espn_circuit_breaker", CircuitBreaker("route_" + mod.__name__, 50, 60))
        for cache in (mod._scoreboard_cache, mod._live_summary_cache, mod._pregame_summary_cache):
            cache._fresh.clear()
            cache._last_known.clear()
    for name in ("nflverse_enabled", "sportradar_enabled", "nba_stats_enabled"):
        if name in type(settings).model_fields:
            monkeypatch.setattr(settings, name, False)


@pytest.fixture()
def synthetic():
    """Empty registry/routes for synthetic providers; production packages are not loaded."""
    reg, routes = registry.snapshot_state(), capabilities.snapshot_state()
    registry._specs.clear()
    registry._aliases.clear()
    registry._loaded = True
    capabilities._ROUTES.clear()
    yield
    registry.restore_state(reg)
    capabilities.restore_state(routes)


# ----------------------------------------------------------------------------- defaults

def test_default_routes_are_espn_only_and_analytics_empty(monkeypatch):
    # Assert the shipped default, not whatever the developer's .env enables.
    from src.config.settings import settings
    monkeypatch.setattr(settings, "nflverse_enabled", False)
    monkeypatch.setattr(settings, "sportradar_enabled", False)
    monkeypatch.setattr(settings, "nba_stats_enabled", False)
    for sport in SPORTS:
        for capability in (base.SCORES, base.BOX_SCORE, base.INJURIES, base.ROSTER):
            assert [s.key for s in capabilities.routes_for(sport, capability)] == ["espn"]
        expected = {"nfl": ("nflverse",), "nba": ("sportradar", "nba_stats")}.get(sport, ())
        assert capabilities.route_keys(sport, base.ANALYTICS) == expected
        # nflverse, sportradar and nba_stats are off by default, so nothing is dispatchable
        assert capabilities.routes_for(sport, base.ANALYTICS) == []


def test_alias_and_canonical_keys():
    assert registry.canonical_key("live_espn") == "espn"
    for alias in ("the_odds_api", "live_odds_api", "odds_api"):
        assert registry.canonical_key(alias) == "odds_api"
    odds = registry.get_provider("odds_api")
    assert odds.capabilities == frozenset() and odds.budget_kind == "provider_reported"
    assert odds.budget_cap_setting in type(settings).model_fields
    assert odds.credential_settings == ("odds_api_key",)
    assert registry.get_provider("espn").default_feed is True
    keys = [s.key for s in registry.all_providers()]
    assert "live_espn" not in keys and "live_odds_api" not in keys


def test_odds_api_has_no_routes_and_espn_ingest_is_declared_by_reference():
    import src.providers.espn as espn_pkg
    for sport in SPORTS:
        for capability in base.CAPABILITIES:
            assert "odds_api" not in capabilities.route_keys(sport, capability)
    assert espn_pkg.INGEST_CLIENT == "src.ingest.espn_client:EspnIngestClient"
    assert espn_pkg.INGEST_PARSERS == "src.ingest.sports:get_parser"


def test_optional_provider_flags_default_off():
    fields = type(settings).model_fields
    for name in ("nflverse_enabled", "sportradar_enabled", "nba_stats_enabled"):
        assert fields[name].default is False


def test_settlement_never_imports_providers():
    root = Path(__file__).resolve().parent.parent / "src"
    offenders = []
    for path in root.rglob("*.py"):
        if "settle" not in path.name.lower() or "providers" in path.parts:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            if any(n == "src.providers" or n.startswith("src.providers.") for n in names):
                offenders.append(str(path))
    assert offenders == []


def test_no_src_providers_import_of_jobs_or_analytics():
    for path in (Path(__file__).resolve().parent.parent / "src" / "providers").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                mods = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
                assert not any(m.startswith(("src.jobs", "src.analytics")) for m in mods), path


# ----------------------------------------------------------------------------- ESPN ports

@pytest.mark.parametrize("sport", SPORTS)
async def test_espn_scores_through_dispatch(espn, sport):
    async with upstream.http_pool():
        scores = await capabilities.execute_capability(sport, base.SCORES)
        assert scores and all(isinstance(s, FinalScore) and s.sport == sport for s in scores)
        assert all(s.provider_game_key and s.home_label and s.away_label for s in scores)
        only = await capabilities.execute_capability(sport, base.SCORES, game_keys=[scores[0].provider_game_key])
        assert [s.provider_game_key for s in only] == [scores[0].provider_game_key]
        assert await capabilities.execute_capability(sport, base.SCORES, game_keys=["nope"]) == []


@pytest.mark.parametrize("sport", SPORTS)
async def test_espn_box_score_injuries_roster_through_dispatch(espn, sport):
    async with upstream.http_pool():
        box = await capabilities.execute_capability(sport, base.BOX_SCORE, game_key="G1")
        assert isinstance(box, dict) and box
        injuries = await capabilities.execute_capability(sport, base.INJURIES, game_key="G1")
        assert isinstance(injuries, list)
        assert all(row["side"] in ("home", "away") for row in injuries)
        roster = await capabilities.execute_capability(sport, base.ROSTER, team_key="9")
        assert isinstance(roster, list) and roster


async def test_espn_adapter_validates_arguments(espn):
    async with upstream.http_pool():
        with pytest.raises(ValueError):
            await capabilities.execute_capability("nfl", base.BOX_SCORE, game_key="")
        with pytest.raises(ValueError):
            await capabilities.execute_capability("nhl", base.SCORES)


async def test_espn_5xx_is_transient_and_exhausts_route(espn, monkeypatch):
    def boom(request):
        return httpx.Response(503, json={})
    original = _REAL_CLIENT
    monkeypatch.setattr(upstream.httpx, "AsyncClient",
                        lambda **kw: original(transport=httpx.MockTransport(boom), **kw))
    async with upstream.http_pool():
        with pytest.raises(CapabilityUnavailable) as err:
            await capabilities.execute_capability("nfl", base.ROSTER, team_key="9")
    assert err.value.causes and all("espn" in c for c in err.value.causes)


# ----------------------------------------------------------------------------- dispatch policy

class _Scores:
    def __init__(self, result=None, error=None):
        self.result, self.error, self.calls = result, error, []

    async def fetch_final_scores(self, sport, game_keys=None, *, request_context):
        await request_context.before_request(1)
        self.calls.append(sport)
        if self.error:
            raise self.error
        return self.result


def _spec(key, adapter, **over):
    fields = dict(key=key, label=key, capabilities=frozenset({base.SCORES}), sports=frozenset({"nfl"}),
                  pool=key, breaker_name=key, adapter=adapter)
    fields.update(over)
    return ProviderSpec(**fields)


def _add(spec):
    registry.register_provider(spec)
    capabilities.add_route("nfl", base.SCORES, spec.key)


async def test_ordered_fallback_on_transient_error(synthetic):
    first = _Scores(error=ProviderTransientError("timeout key=SECRET123"))
    second = _Scores(result=["ok"])
    _add(_spec("p1", first))
    _add(_spec("p2", second))
    assert await capabilities.execute_capability("nfl", base.SCORES) == ["ok"]
    assert first.calls == [] or first.calls == ["nfl"]


async def test_all_transient_failures_raise_with_redacted_causes(synthetic):
    _add(_spec("p1", _Scores(error=ProviderTransientError("boom apiKey=SECRET123 " + "x" * 500))))
    with pytest.raises(CapabilityUnavailable) as err:
        await capabilities.execute_capability("nfl", base.SCORES)
    text = " ".join(err.value.causes)
    assert "SECRET123" not in text and all(len(c) < 260 for c in err.value.causes)


async def test_non_transient_errors_propagate_without_fallback(synthetic):
    second = _Scores(result=["ok"])
    _add(_spec("p1", _Scores(error=KeyError("bad shape"))))
    _add(_spec("p2", second))
    with pytest.raises(KeyError):
        await capabilities.execute_capability("nfl", base.SCORES)
    assert second.calls == []


def test_disabled_and_unconfigured_providers_are_filtered(synthetic, monkeypatch):
    monkeypatch.setattr(settings, "nflverse_enabled", False)
    monkeypatch.setattr(settings, "odds_api_key", None)
    _add(_spec("off", _Scores(), enabled_setting="nflverse_enabled"))
    _add(_spec("nokey", _Scores(), credential_settings=("odds_api_key",)))
    _add(_spec("on", _Scores()))
    assert capabilities.route_keys("nfl", base.SCORES) == ("off", "nokey", "on")
    assert [s.key for s in capabilities.routes_for("nfl", base.SCORES)] == ["on"]
    monkeypatch.setattr(settings, "nflverse_enabled", True)
    monkeypatch.setattr(settings, "odds_api_key", "fake")
    assert [s.key for s in capabilities.routes_for("nfl", base.SCORES)] == ["off", "nokey", "on"]


def test_add_route_position_and_duplicates(synthetic):
    _add(_spec("a", _Scores()))
    _add(_spec("b", _Scores()))
    capabilities.add_route("nfl", base.SCORES, "b", position=0)  # duplicate ignored
    assert capabilities.route_keys("nfl", base.SCORES) == ("a", "b")
    registry.register_provider(_spec("c", _Scores()))
    capabilities.add_route("nfl", base.SCORES, "c", position=0)
    assert capabilities.route_keys("nfl", base.SCORES) == ("c", "a", "b")
    with pytest.raises(KeyError):
        capabilities.add_route("nfl", base.SCORES, "missing")
    with pytest.raises(ValueError):
        capabilities.add_route("nhl", base.SCORES, "a")


async def test_execute_operation_rejects_invalid_requests(synthetic):
    spec = _spec("p1", _Scores(result=[]))
    registry.register_provider(spec)
    with pytest.raises(ValueError):
        await capabilities.execute_operation(spec, "fetch_final_scores", sport="nba")
    with pytest.raises(ValueError):
        await capabilities.execute_operation(spec, "fetch_roster", sport="nfl", team_key="1")
    with pytest.raises(ValueError):
        await capabilities.execute_operation(spec, "nonsense", sport="nfl")


async def test_budget_refusal_prevents_adapter_network_entry(synthetic):
    class Refused(Exception):
        pass

    network = []

    class Port:
        async def fetch_final_scores(self, sport, game_keys=None, *, request_context):
            await request_context.before_request(2)
            network.append("http")  # stands in for the outbound request
            return []

    spec = _spec("paid", Port(), budget_kind="provider_reported", budget_period="month",
                 request_costs={"fetch_final_scores": 2})
    _add(spec)
    seen = []

    async def refuse(provider, cost):
        seen.append((provider, cost))
        raise Refused()

    with pytest.raises(Refused):
        await capabilities.execute_capability("nfl", base.SCORES, reserve_budget=refuse)
    assert seen == [("paid", 2)] and network == []

    async def allow(provider, cost):
        seen.append((provider, cost))

    assert await capabilities.execute_capability("nfl", base.SCORES, reserve_budget=allow) == []
    assert network == ["http"]


async def test_budgeted_provider_without_resolver_fails_before_io(synthetic):
    network = []

    class Port:
        async def fetch_final_scores(self, sport, game_keys=None, *, request_context):
            network.append(1)
            return []

    _add(_spec("paid", Port(), budget_kind="persisted_counter", budget_period="day",
               request_costs={"fetch_final_scores": 1}))
    with pytest.raises(ValueError):
        await capabilities.execute_capability("nfl", base.SCORES)
    assert network == []


def test_spec_without_port_for_advertised_capability_refused(synthetic):
    with pytest.raises(ValueError):
        registry.register_provider(_spec("bad", object()))


def test_dropin_provider_is_routed_without_core_changes(tmp_path, monkeypatch):
    import sys
    import textwrap
    import src.providers as pkg
    pkg_dir = tmp_path / "zz_route"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(textwrap.dedent("""
        def register():
            from src.providers import registry, capabilities, base
            class P:
                async def fetch_final_scores(self, sport, game_keys=None, *, request_context):
                    return []
            registry.register_provider(base.ProviderSpec(
                key="zz_route", label="Z", capabilities=frozenset({base.SCORES}),
                sports=frozenset({"nfl"}), pool="zz", breaker_name="zz", adapter=P()))
            capabilities.add_route("nfl", base.SCORES, "zz_route")
    """), encoding="utf-8")
    monkeypatch.setattr(pkg, "__path__", list(pkg.__path__) + [str(tmp_path)])
    monkeypatch.syspath_prepend(str(tmp_path))
    registry._specs.clear()
    registry._aliases.clear()
    capabilities._ROUTES.clear()
    registry._loaded = False  # autouse fixture restores all three
    try:
        assert capabilities.route_keys("nfl", base.SCORES) == ("espn", "zz_route")
    finally:
        for name in [n for n in sys.modules if n.startswith("src.providers.zz_")]:
            del sys.modules[name]


# ----------------------------------------------------------------------------- tagged dispatch

class _Live:
    def __init__(self, result=None, error=None):
        self.result, self.error, self.calls = result, error, []

    async def fetch_live_scoreboard(self, sport, *, request_context):
        await request_context.before_request(1)
        self.calls.append(sport)
        if self.error:
            raise self.error
        return self.result


def _live_add(key, adapter):
    registry.register_provider(_spec(key, adapter, capabilities=frozenset({base.LIVE_SCOREBOARD})))
    capabilities.add_route("nfl", base.LIVE_SCOREBOARD, key)


async def test_tagged_falls_through_refused_and_returns_key(synthetic):
    _live_add("aa", _Live(error=ProviderRefused("HTTP 403")))
    _live_add("bb", _Live(result={"x": 1}))
    assert await capabilities.execute_capability_tagged("nfl", base.LIVE_SCOREBOARD) == ("bb", {"x": 1})
    assert await capabilities.execute_capability("nfl", base.LIVE_SCOREBOARD) == {"x": 1}


async def test_tagged_all_fail_raises_with_both_causes(synthetic):
    _live_add("aa", _Live(error=ProviderRefused("denied apiKey=SECRET123")))
    _live_add("bb", _Live(error=ProviderTransientError("down")))
    with pytest.raises(CapabilityUnavailable) as err:
        await capabilities.execute_capability_tagged("nfl", base.LIVE_SCOREBOARD)
    text = " ".join(err.value.causes)
    assert any(c.startswith("aa:") for c in err.value.causes) and any(c.startswith("bb:") for c in err.value.causes)
    assert "SECRET123" not in text and "http" not in text.lower()


async def test_tagged_non_transient_propagates(synthetic):
    second = _Live(result={"x": 1})
    _live_add("aa", _Live(error=ValueError("bad")))
    _live_add("bb", second)
    with pytest.raises(ValueError):
        await capabilities.execute_capability_tagged("nfl", base.LIVE_SCOREBOARD)
    assert second.calls == []


# ----------------------------------------------------------------------------- ESPN live ports

LIVE_CAPS = (base.LIVE_SCOREBOARD, base.GAME_SUMMARY, base.LIVE_PLAYS, base.LIVE_BOXSCORE)


def test_espn_routes_all_live_capabilities():
    for sport in SPORTS:
        for cap in LIVE_CAPS:
            assert capabilities.route_keys(sport, cap) == ("espn",)


@pytest.mark.parametrize("sport", SPORTS)
async def test_espn_live_scoreboard_tagged(espn, sport):
    async with upstream.http_pool():
        key, body = await capabilities.execute_capability_tagged(sport, base.LIVE_SCOREBOARD)
    assert key == "espn" and isinstance(body, dict) and body.get("games")


@pytest.mark.parametrize("sport", SPORTS)
async def test_espn_live_ports_pass_fresh_only(sport, monkeypatch):
    mod = {"nfl": nfl, "nba": nba, "mlb": mlb}[sport]
    seen = {}

    def rec(name):
        async def fn(*args, **kw):
            seen[name] = (args, kw)
            return {"ok": name}
        return fn

    for name in ("get_scoreboard", "get_game_summary", "get_plays", "get_boxscore"):
        monkeypatch.setattr(mod, name, rec(name))
    assert (await capabilities.execute_capability_tagged(sport, base.LIVE_SCOREBOARD))[0] == "espn"
    await capabilities.execute_capability_tagged(sport, base.GAME_SUMMARY, game_key="G1")
    await capabilities.execute_capability_tagged(sport, base.LIVE_PLAYS, game_key="G1", limit=7, offset=3)
    await capabilities.execute_capability_tagged(sport, base.LIVE_BOXSCORE, game_key="G1")
    assert len(seen) == 4
    assert all(kw.get("fresh_only") is True for _, kw in seen.values())
    args, kw = seen["get_plays"]
    assert args[0] == "G1" and (kw.get("limit", None) == 7 or 7 in args) and (kw.get("offset", None) == 3 or 3 in args)


async def test_espn_live_403_falls_to_fake_fallback(espn, monkeypatch):
    def deny(request):
        return httpx.Response(403, json={})
    monkeypatch.setattr(upstream.httpx, "AsyncClient",
                        lambda **kw: _REAL_CLIENT(transport=httpx.MockTransport(deny), **kw))
    registry.register_provider(_spec("fake", _Live(result={"games": []}),
                                     capabilities=frozenset({base.LIVE_SCOREBOARD})))
    reg, routes = registry.snapshot_state(), capabilities.snapshot_state()
    try:
        capabilities.add_route("nfl", base.LIVE_SCOREBOARD, "fake")
        async with upstream.http_pool():
            key, body = await capabilities.execute_capability_tagged("nfl", base.LIVE_SCOREBOARD)
        assert (key, body) == ("fake", {"games": []})
    finally:
        registry.restore_state(reg)
        capabilities.restore_state(routes)


async def test_espn_live_ports_require_game_key(espn):
    with pytest.raises(ValueError):
        await capabilities.execute_capability_tagged("nfl", base.GAME_SUMMARY, game_key="")
