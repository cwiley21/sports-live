"""Share validated ESPN league payloads across odds cards and live score readers.

One scoreboard request per league URL serves every reader inside the live-status TTL. There is
no stale fallback here: callers keep their own explicit stale / fresh-or-fail policy. Never use
this for settlement reads; those go through `get_game_summary(require_fresh=True)`.
"""

import copy

from src.config import settings
from src.core.resilience import FreshOrStaleCache
from src.providers.espn import transport as espn_transport
from src.core.upstream import coalesce
from src.data.schemas_espn import validate_scoreboard

raw_scoreboards = FreshOrStaleCache(settings.espn_live_status_cache_ttl_seconds, maxsize=16)


@coalesce
async def fetch_scoreboard(url: str, timeout: float, *, force_refresh: bool = False) -> dict:
    """Return the validated raw scoreboard payload (an isolated copy) for `url`.

    `force_refresh=True` skips the shared cache and any in-flight sharing, then stores the
    fresh payload for later readers.
    """
    cached = raw_scoreboards.get_fresh(url)
    if cached is not None and not force_refresh:
        return copy.deepcopy(cached)
    payload = await espn_transport.get_json(url, timeout=timeout)
    validate_scoreboard(payload)
    raw_scoreboards.store(url, copy.deepcopy(payload))
    return payload
