"""Settlement reads must be fresh-or-fail: never served from shared caches, last-known-good
copies, or another caller's in-flight fetch. Covers the straight, parlay and SGP resolvers.

Upstream is an httpx.MockTransport; nothing touches the network or the live database.
"""

from tests._pgdb import pg_engine

import ast
import asyncio
from pathlib import Path
from datetime import datetime, timedelta

import httpx
import pytest
from sqlalchemy.orm import sessionmaker

import main
import src.data.nba as nba
import src.data.nfl as nfl
from src.core import upstream
from src.core.parlay_resolution import resolve_parlay_predictions
from src.core.resilience import CircuitBreaker
from src.models import Prediction, User
from tests.test_parlay_resolution_job import Env, L

NOW = datetime(2026, 10, 12, 12, 0, 0)


def summary(state, home, away):
    competitors = [
        {"team": {"id": "1", "displayName": "Home", "abbreviation": "HOM"}, "homeAway": "home", "score": str(home)},
        {"team": {"id": "2", "displayName": "Away", "abbreviation": "AWY"}, "homeAway": "away", "score": str(away)},
    ]
    return {"header": {"competitions": [{"date": "2026-10-12T00:00Z", "competitors": competitors,
                                         "status": {"type": {"state": state}}}]}}


class Upstream:
    """Mutable fake ESPN summary endpoint with a call counter."""

    def __init__(self, monkeypatch):
        self.payload = summary("post", 24, 20)
        self.status = 200
        self.calls = 0
        self.gate = None  # asyncio.Event: hold non-fresh responses open
        original = httpx.AsyncClient

        async def handler(request):
            self.calls += 1
            if self.gate is not None:
                await self.gate.wait()
            if self.status != 200:
                return httpx.Response(self.status)
            return httpx.Response(200, json=self.payload)

        monkeypatch.setattr(
            upstream.httpx, "AsyncClient",
            lambda **kw: original(transport=httpx.MockTransport(handler), **kw),
        )


@pytest.fixture
def espn(monkeypatch):
    for mod in (nfl, nba):
        monkeypatch.setattr(mod, "espn_circuit_breaker", CircuitBreaker("fresh_test", 50, 60))
        for cache in (mod._live_summary_cache, mod._pregame_summary_cache):
            cache._fresh.clear()
            cache._last_known.clear()
    return Upstream(monkeypatch)


def _seed_stale(mod, state="in", home=10, away=7):
    stale = summary(state, home, away)
    stale["is_stale"] = False
    (mod._live_summary_cache if state == "in" else mod._pregame_summary_cache).store("g1", stale)


@pytest.mark.parametrize("mod", [nfl, nba])
async def test_require_fresh_ignores_cache_and_inflight_reads(espn, mod):
    espn.gate = asyncio.Event()
    background_read = asyncio.create_task(mod.get_game_summary("g1"))  # non-fresh, held open
    await asyncio.sleep(0.05)
    assert espn.calls == 1
    fresh = asyncio.create_task(mod.get_game_summary("g1", require_fresh=True))
    await asyncio.sleep(0.05)
    assert espn.calls == 2  # settlement did not join the other caller's fetch
    espn.gate.set()
    assert (await fresh)["status"]["state"] == "post"
    await background_read


@pytest.mark.parametrize("mod", [nfl, nba])
async def test_require_fresh_skips_warm_cache_and_never_uses_last_known(espn, mod):
    _seed_stale(mod)
    served = await mod.get_game_summary("g1")  # ordinary read: warm cache, no upstream call
    assert served["status"]["state"] == "in" and espn.calls == 0
    settled = await mod.get_game_summary("g1", require_fresh=True)
    assert settled["status"]["state"] == "post" and espn.calls == 1
    espn.status = 401  # 4xx: not retried
    _seed_stale(mod, state="post", home=99, away=0)  # a last-known copy exists
    with pytest.raises(httpx.HTTPStatusError):
        await mod.get_game_summary("g1", require_fresh=True)


def _straight_env(monkeypatch):
    engine = pg_engine()

    factory = sessionmaker(bind=engine, expire_on_commit=False)
    db = factory()
    user = User(username="u", email="u@example.com")
    pred = Prediction(game_id="g1", sport="nfl", game_name="A @ B", prediction_type="moneyline",
                      pick="HOM", wager_amount=100.0, payout_multiplier=2.0,
                      game_start_time=NOW - timedelta(hours=6), created_at=NOW - timedelta(hours=8))
    pred.users.append(user)
    db.add(pred)
    db.commit()
    pid = pred.id
    db.close()
    return factory, pid


async def test_straight_resolver_settles_from_fresh_read_not_cached_copy(espn):
    factory, pid = _straight_env(None)
    _seed_stale(nfl)  # cache says the game is still live
    assert await main._resolve_predictions(session_factory=factory, now=NOW) == 1
    db = factory()
    assert db.get(Prediction, pid).is_correct is True  # settled from upstream's final score
    db.close()


async def test_straight_resolver_does_not_settle_from_last_known_when_upstream_fails(espn):
    factory, pid = _straight_env(None)
    _seed_stale(nfl, state="post", home=99, away=0)
    espn.status = 401
    assert await main._resolve_predictions(session_factory=factory, now=NOW) == 0
    db = factory()
    assert db.get(Prediction, pid).is_correct is None
    db.close()


async def test_parlay_fetch_is_fresh_and_fails_to_none_without_stale_fallback(espn):
    _seed_stale(nfl)
    game = await main._parlay_fetch_game("nfl", "g1")
    assert game["status"]["state"] == "post" and espn.calls == 1
    _seed_stale(nfl, state="post", home=99, away=0)
    espn.status = 401
    assert await main._parlay_fetch_game("nfl", "g1") is None


async def test_parlay_resolver_voids_box_unavailable_even_with_cached_copy(espn):
    env = Env()
    _seed_stale(nfl, state="post", home=99, away=0)
    espn.status = 401
    pid = env.parlay([L("g1")])
    later = NOW + timedelta(days=2)
    await resolve_parlay_predictions(env.f, fetch_game_fn=main._parlay_fetch_game,
                                     settle_fn=env.settle, now=later)
    assert [leg.leg_status for leg in env.legs(pid)] == ["void"]
    assert env.legs(pid)[0].void_reason == "box_unavailable"


def test_sgp_resolution_never_reads_shared_upstream_caches():
    """SGP settles from ingested box rows; its only network path is the uncached ingest client."""
    import inspect
    import src.core.parlay_resolution as parlay_resolution
    import src.core.resolution as resolution
    import src.core.sgp_resolution as sgp_resolution
    for module in (sgp_resolution, parlay_resolution, resolution):
        source = inspect.getsource(module)
        assert "upstream" not in source and "scoreboards" not in source and "coalesce" not in source


async def test_sgp_inline_ingest_uses_private_client_not_pool(monkeypatch):
    seen = []
    order = []

    class FakeIngestClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get_summary(self, sport, espn_id):
            order.append("fetch")
            return {"summary": espn_id}

        async def league_team_ids(self, sport):
            return set()

    async def fake_ingest(db, client, sport, espn_id, *, summary=None):
        # WR-02: the network fetch happens first; ingest only does the DB write.
        order.append("ingest")
        assert summary == {"summary": espn_id}
        seen.append((type(client).__name__, sport, espn_id, dict(upstream._clients or {})))

    import src.ingest.espn_client as espn_client
    import src.ingest.ingest as ingest
    monkeypatch.setattr(espn_client, "EspnIngestClient", FakeIngestClient)
    monkeypatch.setattr(ingest, "ingest_game", fake_ingest)
    monkeypatch.setattr(main.settings, "ingest_jobs_enabled", True)
    async with upstream.http_pool():
        await main._sgp_ingest_fn(None, "nfl", "g1")
    assert seen == [("FakeIngestClient", "nfl", "g1", {})]
    assert order == ["fetch", "ingest"]


# ---- Phase 11 (11-14): isolation from shared caches and non-ESPN modules (D-07)

_FORBIDDEN_MODULES = ("src.data.scoreboards", "src.data.live_quotes", "src.core.live_odds",
                      "src.providers", "src.linking", "src.analytics", "src.jobs", "src.settlement")
_FORBIDDEN_NAMES = {"raw_scoreboards", "live_quotes", "memoize", "coalesce", "providers", "linking",
                    "analytics", "jobs", "settlement"}


def _is_forbidden(module):
    module = module or ""
    return any(module == f or module.startswith(f + ".") for f in _FORBIDDEN_MODULES)


def _import_violations(tree):
    bad = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            bad += [a.name for a in node.names if _is_forbidden(a.name)]
        elif isinstance(node, ast.ImportFrom):
            if _is_forbidden(node.module):
                bad.append(node.module)
            # "from src import providers" style
            bad += [f"{node.module}.{a.name}" for a in node.names if _is_forbidden(f"{node.module}.{a.name}")]
    return bad


def _function(tree, name):
    for node in ast.walk(tree):
        if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef)) and node.name == name:
            return node
    raise AssertionError(f"{name} not found")


def test_settlement_imports_no_shared_or_non_espn_modules():
    root = Path(main.__file__).parent
    for rel in ("src/core/resolution.py", "src/core/sgp_resolution.py", "src/core/parlay_resolution.py"):
        tree = ast.parse((root / rel).read_text(encoding="utf-8"))
        assert _import_violations(tree) == [], rel
    main_tree = ast.parse((root / "main.py").read_text(encoding="utf-8"))
    for name in ("_resolve_predictions", "_parlay_fetch_game"):
        fn = _function(main_tree, name)
        assert _import_violations(fn) == [], name
        refs = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)}
        refs |= {n.attr for n in ast.walk(fn) if isinstance(n, ast.Attribute)}
        assert not refs & _FORBIDDEN_NAMES, (name, refs & _FORBIDDEN_NAMES)
        calls = [n for n in ast.walk(fn) if isinstance(n, ast.Call)
                 and isinstance(n.func, ast.Attribute) and n.func.attr == "get_game_summary"]
        assert calls, name
        for call in calls:
            kw = {k.arg: k.value for k in call.keywords}
            assert isinstance(kw.get("require_fresh"), ast.Constant) and kw["require_fresh"].value is True
    # the checker itself flags a violation
    assert _import_violations(ast.parse("import src.providers\nfrom src.jobs import x")) == ["src.providers", "src.jobs", "src.jobs.x"]


WRONG = summary("post", 0, 99)  # wrong winner: HOM loses


def _poison_everything():
    from src.data.scoreboards import raw_scoreboards
    import src.data.mlb as mlb
    for mod in (nfl, nba, mlb):
        for cache in (mod._live_summary_cache, mod._pregame_summary_cache):
            cache._fresh.clear()
            cache._last_known.clear()
            poisoned = dict(WRONG, is_stale=False)
            cache.store("g1", poisoned)
    raw_scoreboards.store("https://example.test/scoreboard", {"events": [], "poison": True})
    raw_scoreboards.store("g1", WRONG)


async def test_settlement_ignores_poisoned_cache(espn):
    # straight pick
    factory, pid = _straight_env(None)
    _poison_everything()
    assert await main._resolve_predictions(session_factory=factory, now=NOW) == 1
    assert espn.calls >= 1
    db = factory()
    assert db.get(Prediction, pid).is_correct is True  # settled by the fresh 24-20 payload
    db.close()


async def test_parlay_settlement_ignores_poisoned_cache(espn):
    # Independent scenarios get independent fixture isolation on the shared DB.
    # Game-parlay leg through the real resolver path.
    env = Env()
    _poison_everything()
    ppid = env.parlay([L("g1")])
    await resolve_parlay_predictions(env.f, fetch_game_fn=main._parlay_fetch_game,
                                     settle_fn=env.settle, now=NOW + timedelta(days=2))
    assert [leg.leg_status for leg in env.legs(ppid)] == ["won"]


async def test_sgp_settlement_ignores_poisoned_cache(espn):
    # SGP reads only DB rows: poisoned caches and a network block change nothing.
    from tests.test_sgp_resolution_job import Env as SgpEnv, at, seed_players
    sgp_env = SgpEnv()
    sgp_env.game()
    _poison_everything()
    spid, _user = sgp_env.entry(seed_players(sgp_env, [20, 20, 20]))
    calls_before = espn.calls
    from src.core.sgp_resolution import resolve_sgp_predictions
    assert await resolve_sgp_predictions(sgp_env.f, now=at(6), settle_fn=sgp_env.settle) == 1
    assert sgp_env.pred(spid).points_awarded == 400
    assert espn.calls == calls_before
