"""Per-player news from ESPN's fantasy player-news feed (fantasy/v2 .../news/players)."""
import logging
from datetime import datetime, timezone

from src.config import settings
from src.core.resilience import FreshOrStaleCache, espn_circuit_breaker, espn_live_policy, retry_with_backoff
from src.providers.espn import transport as espn_transport
from src.core.upstream import coalesce

logger = logging.getLogger("nfl_live.data.player_news")

FANTASY_CODE = {"nfl": "ffl", "nba": "fba", "mlb": "flb"}
FEED_URL = "https://site.api.espn.com/apis/fantasy/v2/games/{code}/news/players"
MAX_ARTICLES = 10

_cache = FreshOrStaleCache(ttl_seconds=settings.cache_ttl_news, maxsize=512)


def parse_player_news(payload: dict, limit: int = MAX_ARTICLES) -> list[dict]:
    """Map ESPN fantasy feed items to the NewsItem shape (headline/description/published/link/image)."""
    out = []
    for item in (payload or {}).get("feed") or []:
        links = item.get("links") or {}
        link = ((links.get("web") or {}).get("href")) or ((links.get("mobile") or {}).get("href"))
        images = item.get("images") or []
        out.append(
            {
                "headline": item.get("headline"),
                "description": item.get("description") or item.get("story"),
                "published": item.get("published"),
                "link": link,
                "image": (images[0] or {}).get("url") if images else None,
            }
        )
    out.sort(key=lambda a: a["published"] or "", reverse=True)
    return out[:limit]


@coalesce
async def get_player_news(sport: str, espn_id: str) -> dict:
    """Recent news for one player. Empty list (never an error) when ESPN has nothing or fails."""
    code = FANTASY_CODE.get(sport)
    if code is None:
        return {"articles": [], "lastUpdated": datetime.now(timezone.utc).isoformat()}
    key = f"{sport}:{espn_id}"
    cached = _cache.get_fresh(key)
    if cached is not None:
        return cached
    policy = espn_live_policy()

    async def _do_fetch() -> dict:
        return await espn_transport.get_json(FEED_URL.format(code=code), params={"playerId": espn_id}, timeout=policy.timeout)

    try:
        payload = await retry_with_backoff(_do_fetch, policy, breaker=espn_circuit_breaker, source="espn")
    except Exception as exc:
        logger.warning("player news fetch failed for %s: %s", key, exc)
        stale = _cache.get_stale(key)
        if stale is not None:
            return stale
        return {"articles": [], "lastUpdated": datetime.now(timezone.utc).isoformat()}
    result = {"articles": parse_player_news(payload), "lastUpdated": datetime.now(timezone.utc).isoformat()}
    _cache.store(key, result)
    return result
