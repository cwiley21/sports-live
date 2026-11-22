"""Manual, networked Sportradar NBA v8 shape check. Never imported by tests.

Usage (key from the process environment only):
    SPORTRADAR_API_KEY=... uv run python tests/fixtures/sportradar/record_shapes.py

Makes at most 5 GET requests, saves raw responses to the gitignored _live/
folder and prints key-name differences only (no bodies, headers or key).
"""

import datetime as dt
import json
import subprocess
import sys
import time
from pathlib import Path

import httpx
from os import environ

HERE = Path(__file__).resolve().parent
LIVE = HERE / "_live"
BASE = "https://api.sportradar.com/nba/trial/v8/en/"
DELAY = 1.2


def keyset(obj, prefix=""):
    """Collect dotted key names; list items are merged under 'name[]'."""
    out = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            path = f"{prefix}.{k}" if prefix else k
            out.add(path)
            out |= keyset(v, path)
    elif isinstance(obj, list):
        for item in obj:
            out |= keyset(item, prefix + "[]")
    return out


def numbers(obj, part):
    vals = []
    kids = obj.items() if isinstance(obj, dict) else enumerate(obj) if isinstance(obj, list) else []
    for k, v in kids:
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            if part in str(k):
                vals.append(float(v))
        else:
            vals += numbers(v, part)
    return vals


def find_teams(o, teams=None):
    teams = [] if teams is None else teams
    if isinstance(o, dict) and isinstance(o.get("teams"), list):
        teams.extend(o["teams"])
    for v in o.values() if isinstance(o, dict) else o if isinstance(o, list) else []:
        find_teams(v, teams)
    return teams


def main():
    if "SPORTRADAR_API_KEY" not in environ:
        sys.exit("SPORTRADAR_API_KEY is not set in the environment; nothing done.")
    key = environ["SPORTRADAR_API_KEY"].strip().strip('"').strip("'")
    if not key:
        sys.exit("SPORTRADAR_API_KEY is empty; nothing done.")
    tracked = subprocess.run(
        ["git", "ls-files", "--", str(LIVE)], capture_output=True, text=True, cwd=HERE
    ).stdout.strip()
    if tracked:
        sys.exit("_live/ contains tracked files; refusing to run.")
    LIVE.mkdir(exist_ok=True)

    today = dt.datetime.now(dt.timezone.utc).date()
    year = today.year if today.month >= 10 else today.year - 1
    y = today - dt.timedelta(days=1)
    team_id = None
    steps = [
        ("hierarchy", "league/hierarchy.json", "hierarchy"),
        ("team_profile", "teams/{tid}/profile.json", "team_profile_1"),
        ("team_statistics", f"seasons/{year}/REG/teams/{{tid}}/statistics.json", "team_statistics_1"),
        ("daily_schedule", f"games/{y.year}/{y.month:02d}/{y.day:02d}/schedule.json", "daily_schedule"),
    ]
    with httpx.Client(headers={"x-api-key": key, "Accept": "application/json"}, timeout=30) as c:
        for i, (name, path, fixture) in enumerate(steps):
            if i:
                time.sleep(DELAY)
            if "{tid}" in path:
                if not team_id:
                    print(f"{name}: skipped (no team id)"); continue
                path = path.format(tid=team_id)
            try:
                r = c.get(BASE + path)
            except httpx.HTTPError as exc:
                # httpx error text can echo header values (the key): print the type only.
                sys.exit(f"{name}: request failed ({type(exc).__name__}); stopping.")
            if r.status_code != 200:
                print(f"{name}: HTTP {r.status_code}")
                continue
            data = r.json()
            (LIVE / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")
            if name == "hierarchy":
                teams = find_teams(data)
                team_id = teams[0].get("id") if teams else None
                print(f"hierarchy: team count = {len(teams)}")
            fx = json.loads((HERE / f"{fixture}.json").read_text(encoding="utf-8"))
            real_k, fx_k = keyset(data), keyset(fx)
            print(f"{name}: only in real = {sorted(real_k - fx_k)}")
            print(f"{name}: only in fixture = {sorted(fx_k - real_k)}")
            if name == "team_profile":
                players = data.get("players", [])
                print("position values:", sorted({str(p.get("position")) for p in players}))
                print("primary_position values:", sorted({str(p.get("primary_position")) for p in players}))
                print("birth_date present:", any("birth_date" in p for p in players),
                      "| birthdate present:", any("birthdate" in p for p in players))
            if name == "team_statistics":
                pct = numbers(data, "pct")
                if pct:
                    print("percent fields:", "fractions (max <= 1)" if max(pct) <= 1 else "percents (max > 1)")
                else:
                    print("percent fields: none found")


if __name__ == "__main__":
    main()
