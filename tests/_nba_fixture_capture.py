"""Developer-only stats.nba.com fixture capture and derived-value export (Phase 14, plan 14-09).

RUN THIS FROM A HOME MACHINE ONLY. stats.nba.com blocks cloud and CI addresses by hanging
the connection, so CI never runs this file and it must never run in a cloud session. It is
not collected by pytest (leading underscore, no test_ functions) and it refuses to start when
the CI or GITHUB_ACTIONS environment variable is set.

Two subcommands (run from the repo root; `uv run --no-sync python` skips the project sync):

  capture        calls the production paced client (src.providers.stats_nba.http.get_json, the
                 same headers, pacing and circuit breaker the app uses) once for each of eight
                 endpoint units and writes trimmed JSON into tests/fixtures/stats_nba/captured/.
                 It does NOT need NBA_STATS_ENABLED: that flag only gates the scheduled jobs and
                 provider registration, never this client. It makes no database access.
  export-derived reads OUR rollup tables (nba_team_game / nba_player_game) with the same pooled
                 sums as src/nba_analytics/mirror.py and writes captured/derived_reference.json.
                 It opens one READ ONLY transaction and rolls it back: nothing is written.
                 With --in-memory it does not read the rollup tables at all: it rebuilds the
                 season's team-game rows from the stored ESPN box scores with the current
                 rollup.build_season (no writes), so the reference reflects the current calc
                 version even before the rollup tables have been rebuilt.

Capture rules: one request at a time, spaced by the client's pacing; the client's own retry
delays are switched off here, so the FIRST timeout, 403, 429 or 5xx stops the whole run (no
retry loop, per threat T-14-36). Only the response result sets are saved (name, headers, rows),
never request headers, cookies or the response envelope (T-14-35). Review `git diff` before
committing the fixtures.

Learner note: a "result set" is stats.nba.com's table shape: a name, a list of column headers
and a list of rows. Trimming keeps every header (so column names stay verifiable) and only the
first few rows (so the repo stays small).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable, Optional

# `python tests/_nba_fixture_capture.py` puts tests/ (not the repo root) on sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

CAPTURED_DIR = Path(__file__).resolve().parent / "fixtures" / "stats_nba" / "captured"
SEASON_TYPE = "REG"

# Rows kept per result set name; every other set is kept whole (headers are always kept).
ROW_LIMITS = {"LeagueDashPlayerStats": 30, "Lineups": 40, "Shot_Chart_Detail": 200}

DERIVED_FILE = "derived_reference.json"


@dataclass(frozen=True)
class Unit:
    """One capture request: where it is saved, which endpoint, and how to build its params."""

    filename: str
    endpoint: str
    kwargs: dict
    measure: Optional[str] = None  # MeasureType, for the header contract check


def capture_units(season: int, team_id: str, player_id: str) -> list[Unit]:
    """The eight units, first one doubles as the block canary (a hang here means stop)."""
    base = {"season_label": season, "season_type": SEASON_TYPE}
    return [
        Unit("team_advanced.json", "leaguedashteamstats", {**base, "measure_type": "Advanced"}, "Advanced"),
        Unit("team_four_factors.json", "leaguedashteamstats",
             {**base, "measure_type": "Four Factors"}, "Four Factors"),
        Unit("player_advanced.json", "leaguedashplayerstats", {**base, "measure_type": "Advanced"}, "Advanced"),
        Unit("lineups_team.json", "leaguedashlineups",
             {**base, "team_id": team_id, "measure_type": "Advanced"}, "Advanced"),
        Unit("onoff_team.json", "teamplayeronoffdetails",
             {**base, "team_id": team_id, "measure_type": "Advanced"}, "Advanced"),
        # Assumption A1: PlayerID=0 returns every shot for the team.
        Unit("shotchart_team.json", "shotchartdetail", {**base, "team_id": team_id}),
        # TeamID 0 + a PlayerID is the standard per-player form (works for a traded player too).
        Unit("shotchart_player.json", "shotchartdetail", {**base, "team_id": "0", "player_id": player_id}),
        Unit("commonplayerinfo.json", "commonplayerinfo", {"player_id": player_id}),
    ]


def trim_payload(payload: dict, limits: Optional[dict] = None) -> dict:
    """Keep only resource + result sets; cut the row lists named in `limits` (default ROW_LIMITS).

    The original container key is preserved ("resultSets" list, or the single "resultSet"), so
    parse.result_sets_to_rows reads the trimmed file exactly like a live response. Nothing else
    from the response is kept.
    """
    limits = ROW_LIMITS if limits is None else limits

    def one(item):
        if not isinstance(item, dict):
            return item
        rows = item.get("rowSet")
        keep = limits.get(item.get("name"))
        if isinstance(rows, list) and keep is not None:
            rows = rows[:keep]
        return {"name": item.get("name"), "headers": item.get("headers"), "rowSet": rows}

    out: dict = {}
    if isinstance(payload.get("resource"), str):
        out["resource"] = payload["resource"]
    many = payload.get("resultSets")
    single = payload.get("resultSet")
    if isinstance(many, list):
        out["resultSets"] = [one(i) for i in many]
    elif isinstance(single, dict):
        out["resultSet"] = one(single)
    elif isinstance(single, list):
        out["resultSet"] = [one(i) for i in single]
    return out


def result_set_sizes(payload: dict) -> dict:
    """{set name: row count} for a (trimmed or raw) payload, for the end-of-run table."""
    items = payload.get("resultSets")
    if items is None:
        single = payload.get("resultSet")
        items = [single] if isinstance(single, dict) else (single or [])
    return {i.get("name"): len(i.get("rowSet") or []) for i in items if isinstance(i, dict)}


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False) + "\n", encoding="utf-8")


def _contract_miss(unit: Unit, payload: dict) -> Optional[str]:
    """Message when the live payload misses a header our endpoints.py requires, else None."""
    from src.providers.stats_nba import endpoints, parse

    required = endpoints.ENDPOINTS[unit.endpoint].required_sets(unit.measure)
    try:
        parse.result_sets_to_rows(payload, required)
    except ValueError as exc:  # message names the set and header only, never row values
        return str(exc)
    return None


async def run_capture(season: int, team_id: str, player_id: str, out_dir: Path = CAPTURED_DIR,
                      fetch: Optional[Callable] = None) -> int:
    """Capture every unit. Returns 0 (all saved), 1 (some failed) or 2 (stopped: blocked/timeout)."""
    from src.providers.base import ProviderThrottled, ProviderTransientError
    from src.providers.stats_nba import endpoints, http

    if fetch is None:
        fetch = http.get_json
        # One attempt per request: the first timeout/403/5xx stops the run, no retry loop.
        http.RETRY_DELAYS = ()

    written: list[str] = []
    failed: list[str] = []
    notes: list[str] = []
    for unit in capture_units(season, team_id, player_id):
        params = endpoints.build_params(unit.endpoint, **unit.kwargs)
        print(f"-> {unit.filename}: {unit.endpoint} ...", flush=True)
        try:
            payload = await fetch(unit.endpoint, params)
        except (ProviderTransientError, ProviderThrottled) as exc:
            print(f"STOP: {unit.filename} failed ({type(exc).__name__}: {exc}).")
            print("This usually means this connection is blocked. Do NOT retry in a loop: wait an "
                  "hour and try again from a different network.")
            _summary(written, failed + [unit.filename], notes)
            return 2
        except ValueError as exc:
            # A 4xx (for example 400 on the team shot chart) or a bad payload: record, keep going.
            print(f"FAILED: {unit.filename}: {exc}")
            failed.append(unit.filename)
            continue
        trimmed = trim_payload(payload)
        sizes = result_set_sizes(trimmed)
        _write_json(out_dir / unit.filename, trimmed)
        written.append(unit.filename)
        notes.append(f"{unit.filename}: " + ", ".join(f"{k}={v}" for k, v in sizes.items()))
        miss = _contract_miss(unit, trimmed)
        if miss:
            notes.append(f"  CONTRACT MISS (fix endpoints.py/normalize.py in plan 14-09 task 3): {miss}")
        if unit.filename == "shotchart_team.json" and not sizes.get("Shot_Chart_Detail"):
            notes.append("  shotchartdetail PlayerID=0 returned NO shots: assumption A1 is wrong; "
                         "record it in NOTICE.md (per-player capture is the fallback)")
    _summary(written, failed, notes)
    return 1 if failed else 0


def _summary(written: list[str], failed: list[str], notes: list[str]) -> None:
    print()
    print(f"Capture date: {date.today().isoformat()}")
    for line in notes:
        print(line)
    if failed:
        print("Failed units: " + ", ".join(failed))
    print("Files written: " + (", ".join(written) if written else "(none)"))


# --------------------------------------------------------------------------- export-derived


SUM_FIELDS = ("pts", "opp_pts", "fga", "fgm", "fg3m", "fta", "tov",
              "opp_fga", "opp_fgm", "opp_fg3m", "opp_fta", "opp_tov", "poss_game", "team_min")


def _team_sums_in_memory(db, season: int, season_type: str) -> list[dict]:
    """The same pooled sums as _team_sums, built from rollup.build_season rows (nothing is stored)."""
    from collections import defaultdict

    from src.nba_analytics import rollup
    from src.nba_analytics.mirror import SEASON_TYPE_INT
    from src.nba_analytics.teams import current_team_ids

    current = current_team_ids()
    totals: dict = defaultdict(lambda: dict.fromkeys(SUM_FIELDS, 0))
    for row in rollup.build_season(db, season)["team_out"]:
        if row["season_type"] != SEASON_TYPE_INT[season_type] or row["team_id"] not in current:
            continue
        acc = totals[row["team_id"]]
        for name in SUM_FIELDS:
            acc[name] += row[name]
    return [{"team_id": tid, **vals} for tid, vals in sorted(totals.items())]


def _team_sums(db, season: int, season_type: str) -> list[dict]:
    """Pooled season sums per current team: the same query as mirror._mirror_teams."""
    from sqlalchemy import func, select

    from src.nba_analytics.mirror import SEASON_TYPE_INT
    from src.nba_analytics.models import NbaTeamGame
    from src.nba_analytics.teams import current_team_ids

    t = NbaTeamGame
    sums = [func.sum(getattr(t, name)).label(name) for name in SUM_FIELDS]
    stmt = (select(t.team_id, *sums)
            .where(t.season == season, t.season_type == SEASON_TYPE_INT[season_type],
                   t.team_id.in_(sorted(current_team_ids())))
            .group_by(t.team_id).order_by(t.team_id))
    return [dict(r) for r in db.execute(stmt).mappings()]


def compute_team_reference(db, season: int, season_type: str = SEASON_TYPE, in_memory: bool = False) -> dict:
    """{NBA.com TEAM_ID: our derived team values}; None values (zero denominators) are kept as null."""
    from src.nba_analytics import derive, teams

    out: dict = {}
    sums = _team_sums_in_memory if in_memory else _team_sums
    for r in sums(db, season, season_type):
        poss = r["poss_game"]
        off = derive.off_rating(r["pts"], poss)
        dfn = derive.def_rating(r["opp_pts"], poss)
        out[teams.espn_to_nba(r["team_id"])] = {
            "espn_team_id": str(r["team_id"]),
            "off_rating": off,
            "def_rating": dfn,
            "net_rating": derive.net_rating(off, dfn),
            "pace": derive.pace(poss, r["team_min"]),
            "ts_pct": derive.ts_pct(r["pts"], r["fga"], r["fta"]),
            "efg_pct": derive.efg_pct(r["fgm"], r["fg3m"], r["fga"]),
            "tov_rate": derive.team_tov_rate(r["tov"], poss),
            "opp_efg_pct": derive.efg_pct(r["opp_fgm"], r["opp_fg3m"], r["opp_fga"]),
            "opp_tov_rate": derive.team_tov_rate(r["opp_tov"], poss),
            "possessions": poss,
        }
    return out


def compute_player_reference(db, season: int, nba_player_ids: list, season_type: str = SEASON_TYPE) -> dict:
    """{NBA.com PLAYER_ID: our derived player values} for the ids that link to an ESPN player.

    Ids with no decided identity link, or no rollup rows, are listed under "_unresolved" so the
    reference test can say exactly which players could not be compared.
    """
    from sqlalchemy import func, select

    from src.models import Player
    from src.nba_analytics import derive
    from src.nba_analytics.mirror import SEASON_TYPE_INT, _player_parts
    from src.nba_analytics.models import NbaPlayerGame
    from src.nba_analytics.stats_writers import resolve_player_key

    st = SEASON_TYPE_INT[season_type]
    espn_of: dict[str, str] = {}
    unresolved: list[str] = []
    for nba_id in nba_player_ids:
        key = resolve_player_key(db, str(nba_id))
        if key and key.startswith("espn:"):
            espn_of[str(nba_id)] = key.split(":", 1)[1]
        else:
            unresolved.append(str(nba_id))

    p = NbaPlayerGame
    parts = _player_parts(db, season, st)
    rows = db.execute(
        select(p.player_id, Player.espn_id, func.sum(p.minutes).label("minutes"),
               func.sum(p.pts).label("pts"), func.sum(p.fga).label("fga"), func.sum(p.fgm).label("fgm"),
               func.sum(p.fg3m).label("fg3m"), func.sum(p.fta).label("fta"), func.sum(p.tov).label("tov"))
        .select_from(p).join(Player, (Player.id == p.player_id) & (Player.sport == "nba"))
        .where(p.season == season, p.season_type == st, Player.espn_id.in_(sorted(set(espn_of.values()))))
        .group_by(p.player_id, Player.espn_id)).mappings().all() if espn_of else []
    by_espn = {str(r["espn_id"]): r for r in rows}

    out: dict = {}
    for nba_id, espn_id in espn_of.items():
        r = by_espn.get(espn_id)
        if r is None:
            unresolved.append(nba_id)
            continue
        mine = parts.get(r["player_id"], {"usage": [], "ast": []})
        out[nba_id] = {
            "espn_player_id": espn_id,
            "ts_pct": derive.ts_pct(r["pts"], r["fga"], r["fta"]),
            "efg_pct": derive.efg_pct(r["fgm"], r["fg3m"], r["fga"]),
            "usage_pct": derive.pooled_ratio(mine["usage"]),
            "ast_rate": derive.pooled_ratio(mine["ast"]),
            "tov_rate": derive.tov_rate(r["tov"], r["fga"], r["fta"]),
            "minutes": float(r["minutes"]),
        }
    out["_unresolved"] = sorted(set(unresolved))
    return out


def captured_player_ids(captured_dir: Path = CAPTURED_DIR) -> list[str]:
    """PLAYER_ID values (as strings) from captured/player_advanced.json."""
    payload = json.loads((captured_dir / "player_advanced.json").read_text(encoding="utf-8"))
    items = payload.get("resultSets") or [payload.get("resultSet")]
    for item in items:
        if isinstance(item, dict) and item.get("name") == "LeagueDashPlayerStats":
            idx = item["headers"].index("PLAYER_ID")
            return [str(row[idx]) for row in item["rowSet"]]
    raise SystemExit("player_advanced.json has no LeagueDashPlayerStats set; run capture first")


def build_reference(db, season: int, player_ids: list, season_type: str = SEASON_TYPE,
                    in_memory: bool = False) -> dict:
    from src.nba_analytics import derive

    teams_ref = compute_team_reference(db, season, season_type, in_memory)
    players_ref = compute_player_reference(db, season, player_ids, season_type)
    return {
        "season": season,
        "season_type": season_type,
        "calc_version": derive.CALC_VERSION,
        "exported_on": date.today().isoformat(),
        "teams": teams_ref,
        "players": players_ref,
    }


def run_export_derived(season: int, out_dir: Path = CAPTURED_DIR, in_memory: bool = False) -> int:
    """Open ONE read-only transaction, compute the reference, roll back, write the JSON file."""
    from sqlalchemy import text

    from src.core.database import SessionLocal

    player_ids = captured_player_ids(out_dir)
    db = SessionLocal()
    try:
        db.execute(text("SET TRANSACTION READ ONLY"))  # must be the first statement; nothing can write
        reference = build_reference(db, season, player_ids, in_memory=in_memory)
    finally:
        db.rollback()
        db.close()
    if not reference["teams"]:
        print("No derived team rows found. Run the rollup first (nba_team_game is empty for this season).")
        return 1
    _write_json(out_dir / DERIVED_FILE, reference)
    unresolved = reference["players"].get("_unresolved", [])
    print(f"teams: {len(reference['teams'])}, players: {len(reference['players']) - 1}, "
          f"unresolved players: {len(unresolved)}")
    print(f"Files written: {DERIVED_FILE}")
    return 0


# --------------------------------------------------------------------------- CLI


def _digits(value: str) -> str:
    if not value.isdigit() or len(value) > 12:
        raise argparse.ArgumentTypeError("must be a numeric NBA.com id")
    return value


def main(argv: Optional[list] = None) -> int:
    if os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS"):
        print("Refusing to run: this is a developer-only script (home machine, never CI).", file=sys.stderr)
        return 2
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    cap = sub.add_parser("capture", help="call stats.nba.com (8 paced requests) and write captured/*.json")
    cap.add_argument("--season", type=int, required=True, help="ESPN end-year label (2026 = 2025-26)")
    cap.add_argument("--team", type=_digits, required=True, help="NBA.com TEAM_ID, e.g. 1610612738")
    cap.add_argument("--player", type=_digits, required=True, help="NBA.com PERSON_ID, e.g. 1628369")
    exp = sub.add_parser("export-derived", help="write captured/derived_reference.json from our tables")
    exp.add_argument("--season", type=int, required=True)
    exp.add_argument("--in-memory", action="store_true",
                     help="rebuild team-game rows from ESPN box scores (read-only) instead of reading nba_team_game")
    args = parser.parse_args(argv)
    if args.cmd == "capture":
        return asyncio.run(run_capture(args.season, args.team, args.player))
    return run_export_derived(args.season, in_memory=args.in_memory)


if __name__ == "__main__":
    raise SystemExit(main())
