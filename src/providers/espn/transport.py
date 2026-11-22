"""Stateless ESPN GET helpers on the 'espn' upstream pool.

No state of any kind lives here. Callers keep ownership of everything stateful and
layered above the request.
"""
from typing import Any, Callable, Optional

import httpx

from src.core.upstream import upstream_client


async def get_response(url: str, *, params: Optional[dict] = None, timeout: float = 5.0,
                       client_factory: Optional[Callable] = None) -> httpx.Response:
    """GET url on the espn pool; raise on HTTP error status; return the response."""
    async with (client_factory or upstream_client)(timeout=timeout, provider="espn") as client:
        if params is None:
            response = await client.get(url)
        else:
            response = await client.get(url, params=params)
        response.raise_for_status()
        return response


async def get_json(url: str, *, params: Optional[dict] = None, timeout: float = 5.0,
                       client_factory: Optional[Callable] = None) -> Any:
    """GET url on the espn pool and return the decoded JSON body."""
    async with (client_factory or upstream_client)(timeout=timeout, provider="espn") as client:
        if params is None:
            response = await client.get(url)
        else:
            response = await client.get(url, params=params)
        response.raise_for_status()
        return response.json()
