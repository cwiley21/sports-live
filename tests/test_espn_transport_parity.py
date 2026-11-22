"""Parity and static gates for the stateless ESPN transport (plan 11-16)."""
import ast
from pathlib import Path

import httpx
import pytest

from src.core import upstream
from src.providers.espn import transport

ROOT = Path(__file__).resolve().parent.parent
FORBIDDEN_NAMES = {"cache", "coalesce", "memoize", "retry_with_backoff", "CircuitBreaker", "FreshOrStaleCache"}


def _tree(rel: str) -> ast.Module:
    return ast.parse((ROOT / rel).read_text(encoding="utf-8"))


def _upstream_client_calls(tree: ast.AST):
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
            if name == "upstream_client":
                yield node


def _provider_of(call: ast.Call):
    for kw in call.keywords:
        if kw.arg == "provider":
            return ast.unparse(kw.value)
    return None


def test_transport_is_stateless():
    tree = _tree("src/providers/espn/transport.py")
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    names |= {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert not (names & FORBIDDEN_NAMES)
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            value = node.value
            assert not isinstance(value, (ast.Dict, ast.List, ast.Set, ast.Call)), ast.unparse(node)


def _mock(monkeypatch, seen):
    original = httpx.AsyncClient

    def handler(request):
        seen.append((str(request.url), request.extensions["timeout"]["read"]))
        return httpx.Response(200, json={"ok": True})

    monkeypatch.setattr(upstream.httpx, "AsyncClient",
                        lambda **kw: original(transport=httpx.MockTransport(handler), **kw))


async def test_transport_uses_espn_pool(monkeypatch):
    seen = []
    _mock(monkeypatch, seen)
    async with upstream.http_pool():
        assert await transport.get_json("https://example.test/a", timeout=1.5) == {"ok": True}
        assert set(upstream._clients) == {"espn"}
    assert seen == [("https://example.test/a", 1.5)]


async def test_transport_params_passthrough(monkeypatch):
    seen = []
    _mock(monkeypatch, seen)
    await transport.get_json("https://example.test/a")
    await transport.get_response("https://example.test/a", params={"event": "7"})
    assert seen[0][0] == "https://example.test/a"
    assert seen[1][0] == "https://example.test/a?event=7"


async def test_transport_raises_on_error_status(monkeypatch):
    original = httpx.AsyncClient
    monkeypatch.setattr(upstream.httpx, "AsyncClient", lambda **kw: original(
        transport=httpx.MockTransport(lambda r: httpx.Response(500)), **kw))
    with pytest.raises(httpx.HTTPStatusError):
        await transport.get_json("https://example.test/a")


MIGRATED = ["src/data/nfl.py", "src/data/features.py", "src/data/scoreboards.py", "src/data/nba.py",
            "src/data/mlb.py", "src/data/odds.py", "src/data/player_news.py"]


@pytest.mark.parametrize("rel", MIGRATED)
def test_no_espn_upstream_client_in_migrated_modules(rel):
    bad = [c.lineno for c in _upstream_client_calls(_tree(rel)) if _provider_of(c) != "'odds_api'"]
    assert bad == []


def test_no_espn_upstream_client_left_in_data():
    for path in sorted((ROOT / "src/data").glob("*.py")):
        for call in _upstream_client_calls(ast.parse(path.read_text(encoding="utf-8"))):
            assert _provider_of(call) is not None, f"{path.name}:{call.lineno}"


def test_odds_api_sites_keep_provider_odds_api():
    calls = list(_upstream_client_calls(_tree("src/data/odds.py")))
    assert len(calls) == 3
    assert all(_provider_of(c) == "'odds_api'" for c in calls)


async def test_transport_honours_client_factory(monkeypatch):
    import contextlib
    got = []

    @contextlib.asynccontextmanager
    async def fake(*, timeout=5.0, provider="espn"):
        got.append((timeout, provider))

        class C:
            async def get(self, url, **kw):
                return httpx.Response(200, json={"f": 1}, request=httpx.Request("GET", url))
        yield C()

    assert await transport.get_json("https://example.test/x", timeout=2.0, client_factory=fake) == {"f": 1}
    assert got == [(2.0, "espn")]


async def test_odds_patch_of_upstream_client_intercepts_espn_odds_fetch(monkeypatch):
    import contextlib
    from src.data import odds
    got = []

    @contextlib.asynccontextmanager
    async def fake(*, timeout=5.0, provider="espn"):
        got.append(provider)

        class C:
            async def get(self, url, **kw):
                return httpx.Response(200, json={}, request=httpx.Request("GET", url))
        yield C()

    monkeypatch.setattr(odds, "upstream_client", fake)
    out = await odds.espn_transport.get_json("https://example.test/x", client_factory=odds.upstream_client)
    assert out == {} and got == ["espn"]


def _fn(tree, name):
    return next(n for n in ast.walk(tree) if isinstance(n, (ast.AsyncFunctionDef, ast.FunctionDef)) and n.name == name)


@pytest.mark.parametrize("rel,names", [(f"src/data/{m}.py", ("get_game_summary", "_fetch_summary_raw")) for m in ("nfl", "nba", "mlb")])
def test_require_fresh_is_explicit_keyword(rel, names):
    tree = _tree(rel)
    for name in names:
        args = _fn(tree, name).args
        assert "require_fresh" in [a.arg for a in args.args + args.kwonlyargs], name
        assert args.kwarg is None, name


def test_fetch_scoreboard_keeps_coalesce_and_force_refresh():
    fn = _fn(_tree("src/data/scoreboards.py"), "fetch_scoreboard")
    assert any(ast.unparse(d) == "coalesce" for d in fn.decorator_list)
    assert "force_refresh" in [a.arg for a in fn.args.kwonlyargs]
