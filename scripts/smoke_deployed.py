"""Smoke check for a deployed API + web pair (stdlib only, read-only GETs).

Usage:
    python scripts/smoke_deployed.py --api https://<api host> --web https://<web host>
        [--nfl-game ID] [--nba-game ID] [--nfl-team ESPN_TEAM_ID] [--nfl-qb ESPN_PLAYER_ID]
        [--season 2025]

Prints one PASS/FAIL/SKIP line per check and exits 1 if any check fails.
No check spends Odds API credits.

/dev/viz is deliberately not checked over HTTP: the SPA host rewrites every path to
index.html, so a 200 proves nothing. Its absence from the bundle is proven by
`npm run check:demo`.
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


BUCKET_KEYS = ["3_or_fewer", "4", "5_plus", "not_charted"]


def _pass_rush_problem(r: Response, subject_kind: str | None = None, subject_key: str | None = None):
    """Return (data, problem); problem is None for a valid public pass-rush payload."""
    if r.status != 200:
        return None, f"status {r.status}"
    data = _json(r)
    if "set-cookie" in r.headers:
        return data, "Set-Cookie present on a public endpoint"
    if not r.headers.get("cache-control", "").startswith("public"):
        return data, f"Cache-Control not public ({r.headers.get('cache-control')})"
    buckets = data.get("buckets")
    if not isinstance(buckets, list):
        return data, "missing buckets"
    keys = [b.get("key") for b in buckets]
    if keys != BUCKET_KEYS:
        return data, f"bucket keys {keys}"
    if not isinstance((data.get("total") or {}).get("dropbacks"), int):
        return data, "total.dropbacks not an int"
    if subject_kind is not None:
        subj = data.get("subject") or {}
        if subj.get("kind") != subject_kind or subj.get("key") != subject_key:
            return data, f"subject {subj}"
    return data, None


def run_checks(
    api: str,
    web: str,
    nfl_game: str | None = None,
    nba_game: str | None = None,
    nfl_team: str | None = None,
    nfl_qb: str | None = None,
    season: int = 2025,
) -> list[Result]:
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
    for path in ("/scores", "/analytics", "/analytics?section=league", "/analytics?section=matchup", "/leagues", "/leagues?sport=mlb&view=playoffs", "/picks", "/login"):
        results.append(_check(f"web {path}", spa(path)))
    for sport, gid in (("nfl", nfl_game), ("nba", nba_game)):
        if gid:
            results.append(_check(f"web /games/{sport}/{gid}", spa(f"/games/{sport}/{gid}")))
        else:
            results.append(Result(f"web /games/{sport}/<id>", "SKIP", f"no --{sport}-game given"))
    results.append(_check("web security headers", security_headers))

    def pass_rush(path, kind=None, key=None):
        def fn():
            data, problem = _pass_rush_problem(fetch(f"{api}{path}"), kind, key)
            if problem:
                return False, problem
            return True, f"total dropbacks={data['total']['dropbacks']}"
        return fn

    def charted():
        r = fetch(f"{api}/analytics/nfl/teams/{nfl_team}/pass-rush?season={season}&side=defense")
        data, problem = _pass_rush_problem(r)
        if problem:
            return False, problem
        four = next(b for b in data["buckets"] if b["key"] == "4").get("dropbacks")
        if season < 2022:
            return True, f"season {season} predates charting; 4-bucket dropbacks={four}"
        return isinstance(four, int) and four > 0, f"season {season} 4-bucket dropbacks={four}"

    if nfl_team:
        base = f"/analytics/nfl/teams/{nfl_team}/pass-rush?season={season}"
        results.append(_check("api pass-rush team public", pass_rush(f"{base}&side=defense")))
        results.append(_check("api pass-rush team offense side", pass_rush(f"{base}&side=offense")))
        results.append(_check("api pass-rush charted season has rusher counts", charted))
    else:
        for n in ("api pass-rush team public", "api pass-rush team offense side",
                  "api pass-rush charted season has rusher counts"):
            results.append(Result(n, "SKIP", "no --nfl-team given"))
    if nfl_qb:
        results.append(_check("api pass-rush qb public", pass_rush(
            f"/analytics/nfl/players/{nfl_qb}/pass-rush?season={season}", "qb", nfl_qb)))
    else:
        results.append(Result("api pass-rush qb public", "SKIP", "no --nfl-qb given"))
    return results


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--api", required=True)
    p.add_argument("--web", required=True)
    p.add_argument("--nfl-game")
    p.add_argument("--nba-game")
    p.add_argument("--nfl-team")
    p.add_argument("--nfl-qb")
    p.add_argument("--season", type=int, default=2025)
    a = p.parse_args(argv)
    results = run_checks(a.api, a.web, a.nfl_game, a.nba_game, a.nfl_team, a.nfl_qb, a.season)
    for r in results:
        print(f"{r.status:4} {r.name}" + (f"  ({r.detail})" if r.detail else ""))
    failed = sum(r.status == "FAIL" for r in results)
    print(f"\n{len(results) - failed} ok, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
