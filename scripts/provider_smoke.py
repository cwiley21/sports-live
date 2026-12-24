"""Plain-GET probe for the live-score provider candidates (Phase 32, PROV-01).

Sends exactly one GET per candidate (MLB Stats API, cdn.nba.com, BALLDONTLIE NFL,
The Odds API) and prints one verdict line each: PASS, BLOCKED, RETRY, CONFIG or SKIP.

Usage (local control run):
    python scripts/provider_smoke.py [--samples] [--timeout N]

Usage on Railway (the image does not contain scripts/, so pipe the file over stdin):
    cat scripts/provider_smoke.py | railway ssh -- sh -c 'cd /app && python - --samples'

Keys are read from the environment only (ODDS_API_KEY, BALLDONTLIE_API_KEY) and are
never printed. Stdlib only, ASCII only.

Rules: the only header added is User-Agent sports-live/1.3 (plus Authorization for
BALLDONTLIE). No cookies, no browser headers, no proxy, no retry with other headers.
A 403 or 429 is a result to record, not something to work around.
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

UA = "sports-live/1.3"
MAX_BYTES = 2_000_000

# name, url (no key), env var or None, required top-level keys (None = top-level list)
CANDIDATES = [
    ("mlb_schedule", "https://statsapi.mlb.com/api/v1/schedule?sportId=1", None,
     ("copyright", "dates")),
    ("nba_scoreboard",
     "https://cdn.nba.com/static/json/liveData/scoreboard/todaysScoreboard_00.json", None,
     ("meta", "scoreboard")),
    ("balldontlie_nfl_games", "https://api.balldontlie.io/nfl/v1/games",
     "BALLDONTLIE_API_KEY", ("data", "meta")),
    # Documented trailing-slash form; no daysFrom (1 credit instead of 2).
    ("odds_nfl_scores",
     "https://api.the-odds-api.com/v4/sports/americanfootball_nfl/scores/",
     "ODDS_API_KEY", None),
]

# Tests point candidates at a local fake server by setting URL_OVERRIDES[name].
URL_OVERRIDES = {}

SECRET_ENV = ("ODDS_API_KEY", "BALLDONTLIE_API_KEY")
_APIKEY_RE = re.compile(r"(apikey=)[^&\s\"']+", re.IGNORECASE)
_secrets = []


def emit(text):
    """Single output path: masks every secret env value and apiKey= query values."""
    out = str(text)
    for s in _secrets:
        out = out.replace(s, "***")
    out = _APIKEY_RE.sub(r"\1***", out)
    print(out)


def fetch(url, headers, timeout):
    """One GET. Returns (status, content_type, body, response_headers)."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, headers=dict(headers))
    try:
        with opener.open(req, timeout=timeout) as r:
            return r.status, r.headers.get("content-type", ""), r.read(MAX_BYTES), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("content-type", ""), e.read(MAX_BYTES), e.headers


def _games_empty(data):
    if isinstance(data, list):
        return len(data) == 0
    if isinstance(data, dict):
        for key in ("dates", "data"):
            if key in data and isinstance(data[key], list):
                return len(data[key]) == 0
        sb = data.get("scoreboard")
        if isinstance(sb, dict) and isinstance(sb.get("games"), list):
            return len(sb["games"]) == 0
    return False


def classify(status, content_type, body, required_keys):
    """Return (verdict, detail, parsed_json_or_None). Verdict: pass/blocked/retry/config."""
    if status in (403, 429):
        return "blocked", "rate limited" if status == 429 else "forbidden", None
    if status in (401, 404):
        return "config", "check key or endpoint; not a reject, not a retry", None
    if status != 200:
        return "retry", "http status %s" % status, None
    head = body.lstrip()[:1]
    if "html" in content_type.lower() or head == b"<":
        return "blocked", "html or challenge page", None
    try:
        data = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        return "retry", "not json", None
    if required_keys is None:
        if not isinstance(data, list):
            return "retry", "expected top-level list", data
    else:
        if not isinstance(data, dict):
            return "retry", "expected top-level object", data
        missing = [k for k in required_keys if k not in data]
        if missing:
            return "retry", "missing keys: " + ",".join(missing), data
    if _games_empty(data):
        return "pass", "parsed, no games to verify", data
    return "pass", "ok", data


def shape_of(data):
    """Names only, never values."""
    if isinstance(data, dict):
        return ",".join(sorted(str(k) for k in data.keys()))
    if isinstance(data, list):
        first = ""
        if data and isinstance(data[0], dict):
            first = "{" + ",".join(sorted(str(k) for k in data[0].keys())) + "}"
        return "list[%d]%s" % (len(data), first)
    return type(data).__name__


def trim(value, depth=4):
    if isinstance(value, dict):
        if depth <= 0:
            return "{...}"
        return {k: trim(v, depth - 1) for k, v in value.items()}
    if isinstance(value, list):
        if depth <= 0:
            return "[...]"
        return [trim(v, depth - 1) for v in value[:2]]
    if isinstance(value, str) and len(value) > 80:
        return value[:80] + "..."
    return value


def probe(name, url, env_var, required_keys, timeout):
    """Returns (verdict_label, parsed_data_or_None)."""
    key = None
    if env_var:
        key = os.environ.get(env_var)
        if not key:
            emit("SKIP %s: %s not set" % (name, env_var))
            return "SKIP", None
        if key not in _secrets:
            _secrets.append(key)
    base = URL_OVERRIDES.get(name, url)
    headers = {"User-Agent": UA}
    if name == "balldontlie_nfl_games":
        headers["Authorization"] = key  # no Bearer prefix
    if name == "odds_nfl_scores":
        base = base + "?apiKey=" + key
    start = time.monotonic()
    try:
        status, ctype, body, rh = fetch(base, headers, timeout)
    except Exception as exc:  # timeout, DNS, connection refused, TLS
        ms = int((time.monotonic() - start) * 1000)
        emit("RETRY %s status=none ms=%d shape=- %s: %s" % (
            name, ms, type(exc).__name__, exc))
        return "RETRY", None
    ms = int((time.monotonic() - start) * 1000)
    verdict, detail, data = classify(status, ctype, body, required_keys)
    label = verdict.upper()
    shape = shape_of(data) if status == 200 and data is not None else "-"
    extra = ""
    if name == "odds_nfl_scores":
        extra = " url_form=slash"
        for h in ("x-requests-remaining", "x-requests-used", "x-requests-last"):
            v = rh.get(h)
            if v is not None:
                extra += " %s=%s" % (h, v)
    emit("%s %s status=%s ms=%d shape=%s %s%s" % (label, name, status, ms, shape, detail, extra))
    return label, data


def main(argv=None):
    ap = argparse.ArgumentParser(description="One plain GET per provider candidate.")
    ap.add_argument("--samples", action="store_true", help="print trimmed samples of passing responses")
    ap.add_argument("--timeout", type=float, default=15.0)
    args = ap.parse_args(argv)
    for var in SECRET_ENV:  # register secrets before any output
        v = os.environ.get(var)
        if v and v not in _secrets:
            _secrets.append(v)
    results = []
    for name, url, env_var, req in CANDIDATES:
        label, data = probe(name, url, env_var, req, args.timeout)
        results.append((name, label, data))
    if args.samples:
        for name, label, data in results:
            if label == "PASS" and data is not None:
                emit("SAMPLE %s %s" % (name, json.dumps(trim(data), sort_keys=True)))
    bad = any(label in ("BLOCKED", "RETRY", "CONFIG") for _, label, _ in results)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
