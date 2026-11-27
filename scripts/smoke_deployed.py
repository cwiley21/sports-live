"""Smoke check for a deployed API + web pair (stdlib only, read-only GETs).

Usage:
    python scripts/smoke_deployed.py --api https://<api host> --web https://<web host>
        [--nfl-game ID] [--nba-game ID]

Prints one PASS/FAIL/SKIP line per check and exits 1 if any check fails.
No check spends Odds API credits.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass

FOREIGN_ORIGIN = "https://evil.example"
TIMEOUT = 20


@dataclass
class Response:
    status: int
    headers: dict[str, str]
    body: bytes


@dataclass
class Result:
    name: str
    status: str  # PASS / FAIL / SKIP
    detail: str = ""


def fetch(url: str, origin: str | None = None) -> Response:
    req = urllib.request.Request(url, headers={"User-Agent": "smoke-deployed/1"})
    if origin:
        req.add_header("Origin", origin)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return Response(r.status, {k.lower(): v for k, v in r.headers.items()}, r.read())
    except urllib.error.HTTPError as e:
        return Response(e.code, {k.lower(): v for k, v in e.headers.items()}, e.read())


def _check(name: str, fn) -> Result:
    try:
        ok, detail = fn()
    except Exception as e:  # network errors count as failures
        return Result(name, "FAIL", f"{type(e).__name__}: {e}")
    return Result(name, "PASS" if ok else "FAIL", detail)


def _json(resp: Response):
    return json.loads(resp.body.decode("utf-8"))


def run_checks(api: str, web: str, nfl_game: str | None = None, nba_game: str | None = None) -> list[Result]:
    api, web = api.rstrip("/"), web.rstrip("/")
    results: list[Result] = []

    def health():
        r = fetch(f"{api}/health")
        data = _json(r) if r.status == 200 else {}
        ok = r.status == 200 and data.get("status") == "healthy" and data.get("environment") == "production"
        return ok, f"{r.status} {data.get('status')}/{data.get('environment')}"

    def cors_allowed():
        r = fetch(f"{api}/auth/providers", origin=web)
        allow = r.headers.get("access-control-allow-origin")
        enabled = [p["name"] for p in _json(r).get("providers", []) if p.get("enabled")] if r.status == 200 else ["?"]
        ok = r.status == 200 and allow == web and not enabled
        return ok, f"{r.status} allow-origin={allow} enabled={enabled}"

    def cors_foreign():
        r = fetch(f"{api}/auth/providers", origin=FOREIGN_ORIGIN)
        allow = r.headers.get("access-control-allow-origin")
        return allow is None, f"allow-origin={allow}"

    def needs_auth(path):
        def fn():
            r = fetch(f"{api}{path}")
            return r.status in (401, 403), str(r.status)
        return fn

    def public_json(path, key):
        def fn():
            r = fetch(f"{api}{path}")
            ok = r.status == 200 and key in _json(r)
            return ok, str(r.status)
        return fn

    def spa(path):
        def fn():
            r = fetch(f"{web}{path}")
            ok = r.status == 200 and b'id="root"' in r.body
            return ok, str(r.status)
        return fn

    def security_headers():
        r = fetch(f"{web}/scores")
        val = r.headers.get("x-content-type-options")
        return val == "nosniff", f"x-content-type-options={val}"

    results.append(_check("api /health", health))
    results.append(_check("api CORS allows web origin", cors_allowed))
    results.append(_check("api CORS rejects foreign origin", cors_foreign))
    results.append(_check("api /my-predictions needs auth", needs_auth("/my-predictions")))
    results.append(_check("api /admin/providers needs auth", needs_auth("/admin/providers")))
    results.append(_check("api /games public", public_json("/games", "games")))
    results.append(_check("api /nba/games public", public_json("/nba/games", "games")))

    def standings_nfl():
        r = fetch(f"{api}/standings/nfl")
        data = _json(r) if r.status == 200 else {}
        ok = r.status == 200 and data.get("sport") == "nfl" and bool(data.get("conferences"))
        return ok, f"{r.status} conferences={len(data.get('conferences') or [])} chip={data.get('chip')}"

    results.append(_check("api /standings/nfl public", standings_nfl))

    def league(sport, n):
        def fn():
            r = fetch(f"{api}/analytics/{sport}/league")
            data = _json(r) if r.status == 200 else {}
            teams = data.get("teams") or []
            ok = r.status == 200 and len(teams) == n and r.headers.get("cache-control", "").startswith("public")
            return ok, f"{r.status} teams={len(teams)} cache={r.headers.get('cache-control')}"
        return fn

    results.append(_check("api /analytics/nfl/league public", league("nfl", 32)))
    results.append(_check("api /analytics/nba/league public", league("nba", 30)))
    for path in ("/scores", "/analytics", "/analytics?section=league", "/leagues", "/leagues?sport=mlb&view=playoffs", "/picks", "/login"):
        results.append(_check(f"web {path}", spa(path)))
    for sport, gid in (("nfl", nfl_game), ("nba", nba_game)):
        if gid:
            results.append(_check(f"web /games/{sport}/{gid}", spa(f"/games/{sport}/{gid}")))
        else:
            results.append(Result(f"web /games/{sport}/<id>", "SKIP", f"no --{sport}-game given"))
    results.append(_check("web security headers", security_headers))
    return results


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--api", required=True)
    p.add_argument("--web", required=True)
    p.add_argument("--nfl-game")
    p.add_argument("--nba-game")
    a = p.parse_args(argv)
    results = run_checks(a.api, a.web, a.nfl_game, a.nba_game)
    for r in results:
        print(f"{r.status:4} {r.name}" + (f"  ({r.detail})" if r.detail else ""))
    failed = sum(r.status == "FAIL" for r in results)
    print(f"\n{len(results) - failed} ok, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
