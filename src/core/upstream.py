"""Application-scoped HTTP connection pools.

Inside `http_pool()` (opened by the FastAPI lifespan) every `upstream_client()` call reuses one
bounded `httpx.AsyncClient` per provider, so ESPN and The Odds API never share connection
limits. Outside it (scripts, ingest, tests) each call opens and closes a private client, so
standalone callers keep working without an application pool.
"""

import asyncio
import copy
import inspect
from contextlib import asynccontextmanager
from functools import wraps

import httpx
from cachetools import TTLCache

_clients: dict[str, httpx.AsyncClient] | None = None
_inflight: dict[tuple, asyncio.Task] = {}

_POOL_LIMITS = dict(max_connections=20, max_keepalive_connections=10)


@asynccontextmanager
async def http_pool():
    """Own connections for one application lifespan."""
    global _clients
    if _clients is not None:
        raise RuntimeError("HTTP pool is already running")
    _clients = {}
    try:
        yield
    finally:
        clients, _clients = _clients, None
        tasks = list(_inflight.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        _inflight.clear()
        await asyncio.gather(*(client.aclose() for client in clients.values()), return_exceptions=True)


class _TimedClient:
    """Pooled client that applies the caller's timeout to each request, not to the pool."""

    def __init__(self, client: httpx.AsyncClient, timeout):
        self.client, self.timeout = client, timeout

    async def get(self, url, **kwargs):
        kwargs.setdefault("timeout", self.timeout)
        return await self.client.get(url, **kwargs)

    def stream(self, method, url, **kwargs):
        """Streaming request (an async context manager), same per-call timeout rule as get()."""
        kwargs.setdefault("timeout", self.timeout)
        return self.client.stream(method, url, **kwargs)


@asynccontextmanager
async def upstream_client(*, timeout=5.0, provider="espn"):
    """Yield an object with `.get()`; pooled per provider when an application pool is running."""
    if _clients is None:
        async with httpx.AsyncClient(timeout=timeout) as client:
            yield client
        return
    if provider not in _clients:
        _clients[provider] = httpx.AsyncClient(timeout=30.0, limits=httpx.Limits(**_POOL_LIMITS))
    yield _TimedClient(_clients[provider], timeout)


# Keyword arguments that mean "this read must reflect upstream right now" (settlement reads,
# explicit refresh). Calls carrying a true value are never joined to another caller's fetch.
_FRESHNESS_FLAGS = ("require_fresh", "force_refresh")


def coalesce(func):
    """Share only overlapping identical calls; never cache completed results or errors.

    - The producer is shielded: one waiter being cancelled does not cancel the fetch for others.
    - The entry is removed on completion (success or error), so errors are not remembered.
    - Every caller gets its own deep copy, so mutating a result cannot affect another caller.
    - Arguments are canonicalised (defaults applied) so `f(x)` and `f(x, flag=False)` share.
    - Calls with `require_fresh=True` or `force_refresh=True` bypass sharing entirely and run
      their own fetch: settlement and explicit refresh must never reuse another caller's read.
    """
    signature = inspect.signature(func)

    @wraps(func)
    async def wrapped(*args, **kwargs):
        bound = signature.bind(*args, **kwargs)
        bound.apply_defaults()
        if any(bound.arguments.get(flag) for flag in _FRESHNESS_FLAGS):
            return await func(*args, **kwargs)
        key = (asyncio.get_running_loop(), func, repr(bound.arguments))
        task = _inflight.get(key)
        if task is None:
            task = asyncio.create_task(func(*args, **kwargs))
            _inflight[key] = task

            def finished(done):
                if _inflight.get(key) is done:
                    _inflight.pop(key, None)
                if not done.cancelled():
                    done.exception()  # consume the error when every waiter has gone away

            task.add_done_callback(finished)
        return copy.deepcopy(await asyncio.shield(task))

    return wrapped


def memoize(*, ttl_seconds, maxsize):
    """Cache successful results of a slower, slow-changing read for `ttl_seconds`.

    Bounded (`maxsize`), concurrent identical calls share one fetch, errors are never stored, and
    every caller receives its own copy. `wrapped.uncached` is the raw function for callers that
    must not read or populate the cache (settlement reads). `wrapped.peek(...)` returns a copy of
    the cached result, or None, and never calls the function (no-network stale reads).
    """
    def decorate(func):
        cache = TTLCache(maxsize=maxsize, ttl=ttl_seconds)

        def _key(args, kwargs):
            return (repr(args), repr(sorted(kwargs.items())))

        @coalesce
        @wraps(func)
        async def wrapped(*args, **kwargs):
            key = _key(args, kwargs)
            if key not in cache:
                cache[key] = await func(*args, **kwargs)
            return copy.deepcopy(cache[key])

        def peek(*args, **kwargs):
            value = cache.get(_key(args, kwargs))
            return None if value is None else copy.deepcopy(value)

        wrapped.cache_clear = cache.clear
        wrapped.cache = cache
        wrapped.peek = peek
        wrapped.uncached = func
        return wrapped
    return decorate
