"""SRV-WR-10: the app's HTTPException handler keeps the headers a route attached (private cache headers)."""
import asyncio
import json

from fastapi import HTTPException


def test_http_exception_headers_survive_the_envelope():
    import main
    exc = HTTPException(status_code=404, detail="run_unavailable",
                        headers={"Cache-Control": "private", "Vary": "Authorization, Cookie"})
    resp = asyncio.run(main.http_exception_handler(None, exc))
    assert resp.status_code == 404
    assert json.loads(resp.body) == {"error": "run_unavailable", "code": "HTTP_404"}
    assert resp.headers["cache-control"] == "private" and resp.headers["vary"] == "Authorization, Cookie"


def test_http_exception_without_headers_still_works():
    import main
    resp = asyncio.run(main.http_exception_handler(None, HTTPException(status_code=403, detail="forbidden")))
    assert resp.status_code == 403 and json.loads(resp.body) == {"error": "forbidden", "code": "HTTP_403"}
