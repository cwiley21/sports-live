"""Manual recorder for the nflverse fixture excerpts (needs network, stdlib only).

Run by hand:  uv run python tests/fixtures/nflverse/record_fixtures.py
pytest never collects this file (python_files = test_*.py). It downloads real nflverse
release assets, keeps tiny excerpts, and rewrites NOTICE.md with source sha256 values.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import sys
import urllib.request
from pathlib import Path

BASE = "https://github.com/nflverse/nflverse-data/releases/download"
OUT = Path(__file__).resolve().parent
FTN_CAP = 60
PART_CAP = 80
PART_COLUMNS = ["nflverse_game_id", "play_id", "route", "was_pressure", "defense_coverage_type",
                "number_of_pass_rushers", "defense_man_zone_type"]
_NULL = ("", "NA")

ASSETS = {
    "pbp_2025": ("pbp", "play_by_play_2025.csv.gz"),
    "pbp_2016": ("pbp", "play_by_play_2016.csv.gz"),
    "week_2025": ("stats_player", "stats_player_week_2025.csv.gz"),
    "reg_2025": ("stats_player", "stats_player_reg_2025.csv.gz"),
    "ngs_passing": ("nextgen_stats", "ngs_passing.csv.gz"),
    "ngs_receiving": ("nextgen_stats", "ngs_receiving.csv.gz"),
    "ngs_rushing": ("nextgen_stats", "ngs_rushing.csv.gz"),
    "ftn": ("ftn_charting", "ftn_charting_2025.csv"),
    "pbp_participation": ("pbp_participation", "pbp_participation_2025.csv"),
    "players": ("players", "players.csv.gz"),
    "games": ("schedules", "games.csv.gz"),
}

_cache: dict[str, bytes] = {}
_sha: dict[str, str] = {}


def fetch(key: str) -> bytes:
    if key not in _cache:
        tag, name = ASSETS[key]
        url = f"{BASE}/{tag}/{name}"
        print("GET", url, file=sys.stderr)
        req = urllib.request.Request(url, headers={"User-Agent": "nfl-live-fixture-recorder"})
        with urllib.request.urlopen(req, timeout=120) as resp:  # noqa: S310 (fixed https host)
            data = resp.read()
        _cache[key] = data
        _sha[key] = hashlib.sha256(data).hexdigest()
    return _cache[key]


def read_rows(key: str):
    """Yield dict rows of an asset; transparently gunzips."""
    data = fetch(key)
    raw = io.BytesIO(data)
    stream = gzip.GzipFile(fileobj=raw) if ASSETS[key][1].endswith(".gz") else raw
    text = io.TextIOWrapper(stream, encoding="utf-8", newline="")
    yield from csv.DictReader(text)


def header_of(key: str) -> list[str]:
    data = fetch(key)
    raw = io.BytesIO(data)
    stream = gzip.GzipFile(fileobj=raw) if ASSETS[key][1].endswith(".gz") else raw
    text = io.TextIOWrapper(stream, encoding="utf-8", newline="")
    return next(csv.reader(text))


def write_csv(path: Path, header: list[str], rows: list[dict]) -> None:
    buf = io.StringIO(newline="")
    w = csv.DictWriter(buf, fieldnames=header, lineterminator="\n", extrasaction="ignore")
    w.writeheader()
    w.writerows(rows)
    payload = buf.getvalue().encode("utf-8")
    if path.suffix == ".gz":
        out = io.BytesIO()
        with gzip.GzipFile(fileobj=out, mode="wb", mtime=0) as gz:
            gz.write(payload)
        payload = out.getvalue()
    path.write_bytes(payload)
    print("wrote", path.name, len(rows), "rows", len(payload), "bytes", file=sys.stderr)


def complete_reg_games(season: int) -> dict[str, dict]:
    """Completed regular-season games from games.csv, keyed by game_id, in file order."""
    out = {}
    for r in read_rows("games"):
        if r["season"] == str(season) and r["game_type"] == "REG" and r["home_score"] != "":
            out[r["game_id"]] = r
    return out


def scan_pbp(key: str, wanted: set[str] | None = None):
    """First pass over pbp: per-game flags (and nothing heavy kept)."""
    flags: dict[str, dict] = {}
    for r in read_rows(key):
        gid = r["game_id"]
        if wanted is not None and gid not in wanted:
            continue
        f = flags.setdefault(gid, {"scr": False, "sack": False, "fl": False, "ids": set()})
        f["scr"] |= r["qb_scramble"] == "1"
        f["sack"] |= r["sack"] == "1"
        f["fl"] |= r["fumble_lost"] == "1" and r["receiver_player_id"] != ""
        for col in ("passer_player_id", "rusher_player_id", "receiver_player_id"):
            if r.get(col):
                f["ids"].add(r[col])
    return flags


def pick_pair(flags: dict[str, dict], order: list[str]) -> list[str]:
    avail = [g for g in order if g in flags]
    for i, a in enumerate(avail):
        for b in avail[i + 1:]:
            u = {k: flags[a][k] or flags[b][k] for k in ("scr", "sack", "fl")}
            if all(u.values()):
                return [a, b]
    raise SystemExit("no 2025 game pair satisfies scramble+sack+receiver fumble lost")


def pbp_rows_for(key: str, game_ids: set[str]) -> list[dict]:
    return [r for r in read_rows(key) if r["game_id"] in game_ids]


def keep(key: str, pred) -> tuple[list[str], list[dict]]:
    return header_of(key), [r for r in read_rows(key) if pred(r)]


def pick_ftn(rows: list[dict]) -> list[dict]:
    blitz = [r for r in rows if (r.get("n_blitzers") or "0") not in ("", "0")]
    if not blitz:
        raise SystemExit("no FTN row with n_blitzers >= 1 in the chosen games")
    chosen = set(id(r) for r in blitz[:30])
    for r in rows:
        if len(chosen) >= FTN_CAP:
            break
        chosen.add(id(r))
    return [r for r in rows if id(r) in chosen]


def pick_participation(rows, pbp_keys: set[tuple[str, str]]) -> list[dict]:
    """<= PART_CAP rows: plays joining the committed pbp excerpt first (a mix of route/pressure
    values), then padding with null-route rows and null-was_pressure rows from anywhere."""
    joined = [r for r in rows if (r["nflverse_game_id"], r["play_id"]) in pbp_keys]
    j_route = [r for r in joined if r["route"] not in _NULL]
    j_null = [r for r in joined if r["route"] in _NULL]
    j_press = [r for r in j_route if r["was_pressure"] == "TRUE"]
    chosen: list[dict] = []
    for group, n in ((j_press, 10), (j_route, 30), (j_null, 15)):
        for r in group:
            if n == 0:
                break
            if not any(r is c for c in chosen):
                chosen.append(r)
                n -= 1
    for r in rows:  # null was_pressure padding (outside the pbp excerpt)
        if len(chosen) >= PART_CAP - 5:
            break
        if r["was_pressure"] in _NULL and r["route"] in _NULL and r["nflverse_game_id"].startswith("2025"):
            chosen.append(r)
    if not any(r["was_pressure"] in _NULL for r in chosen) or len(chosen) < 20:
        raise SystemExit("participation excerpt lacks null was_pressure rows")
    return chosen[:PART_CAP]


def read_pbp_keys(path: Path) -> set[tuple[str, str]]:
    with gzip.open(path, "rt", encoding="utf-8", newline="") as fh:
        return {(r["game_id"], r["play_id"]) for r in csv.DictReader(fh)}


def main() -> None:
    games25 = complete_reg_games(2025)
    flags25 = scan_pbp("pbp_2025", set(games25))
    pair = pick_pair(flags25, list(games25))
    ids25 = flags25[pair[0]]["ids"] | flags25[pair[1]]["ids"]
    write_csv(OUT / "pbp_2025_excerpt.csv.gz", header_of("pbp_2025"), pbp_rows_for("pbp_2025", set(pair)))

    games16 = complete_reg_games(2016)
    rush16 = [r for r in read_rows("ngs_rushing") if r["season"] == "2016"]
    flags16 = scan_pbp("pbp_2016", set(games16))
    g16 = next(g for g in games16 if g in flags16 and any(r["player_gsis_id"] in flags16[g]["ids"] for r in rush16))
    ids16 = flags16[g16]["ids"]
    write_csv(OUT / "pbp_2016_excerpt.csv.gz", header_of("pbp_2016"), pbp_rows_for("pbp_2016", {g16}))

    teams = {(games25[g]["week"], t) for g in pair for t in (games25[g]["home_team"], games25[g]["away_team"])}
    team_names = {t for _, t in teams}
    h, rows = keep("week_2025", lambda r: (r["week"], r["team"]) in teams)
    write_csv(OUT / "stats_player_week_2025_excerpt.csv", h, rows)
    stat_ids = {r["player_id"] for r in rows}
    h, reg = keep("reg_2025", lambda r: r["player_id"] in stat_ids)
    write_csv(OUT / "stats_player_reg_2025_excerpt.csv", h, reg)

    ngs_ids = ids25 | stat_ids
    for fam in ("passing", "receiving"):
        key = f"ngs_{fam}"
        h, rows = keep(key, lambda r: r["season"] == "2025" and r["player_gsis_id"] in ngs_ids)
        write_csv(OUT / f"{key}_excerpt.csv", h, rows)
    h, rows = keep(
        "ngs_rushing",
        lambda r: (r["season"] == "2025" and r["player_gsis_id"] in ngs_ids)
        or (r["season"] == "2016" and r["player_gsis_id"] in ids16),
    )
    write_csv(OUT / "ngs_rushing_excerpt.csv", h, rows)

    h, rows = keep("ftn", lambda r: r["nflverse_game_id"] in set(pair))
    write_csv(OUT / "ftn_charting_2025_excerpt.csv", h, pick_ftn(rows))

    pbp_keys = read_pbp_keys(OUT / "pbp_2025_excerpt.csv.gz")
    write_csv(OUT / "pbp_participation_2025_excerpt.csv", PART_COLUMNS,
              pick_participation(read_rows("pbp_participation"), pbp_keys))

    seen = ngs_ids | ids16
    h, rows = keep("players", lambda r: r["gsis_id"] in seen)
    write_csv(OUT / "players_excerpt.csv", h, rows)

    gids = set(pair) | {g16}
    h, rows = keep(
        "games",
        lambda r: r["game_id"] in gids
        or (r["season"] == "2025" and r["week"] in ("1", "2") and {r["home_team"], r["away_team"]} & team_names),
    )
    write_csv(OUT / "games_excerpt.csv", h, rows)
    write_notice(pair, g16)


FILES = [
    ("pbp_2025_excerpt.csv.gz", "pbp_2025", "CC BY 4.0"),
    ("pbp_2016_excerpt.csv.gz", "pbp_2016", "CC BY 4.0"),
    ("stats_player_week_2025_excerpt.csv", "week_2025", "CC BY 4.0"),
    ("stats_player_reg_2025_excerpt.csv", "reg_2025", "CC BY 4.0"),
    ("ngs_passing_excerpt.csv", "ngs_passing", "CC BY 4.0"),
    ("ngs_receiving_excerpt.csv", "ngs_receiving", "CC BY 4.0"),
    ("ngs_rushing_excerpt.csv", "ngs_rushing", "CC BY 4.0"),
    ("ftn_charting_2025_excerpt.csv", "ftn", "CC BY-SA 4.0"),
    ("pbp_participation_2025_excerpt.csv", "pbp_participation", "CC BY 4.0 (was_pressure FTN-sourced from 2023, CC BY-SA 4.0)"),
    ("players_excerpt.csv", "players", "CC BY 4.0"),
    ("games_excerpt.csv", "games", "CC BY 4.0"),
]


def write_notice(pair: list[str], g16: str) -> None:
    lines = [
        "# nflverse fixture excerpts",
        "",
        "These files are small EXCERPTS of real nflverse release assets "
        "(https://github.com/nflverse/nflverse-data/releases), recorded by `record_fixtures.py`.",
        f"Games: {pair[0]}, {pair[1]} (2025 REG) and {g16} (2016 REG).",
        "",
        "Licences: nflverse data is CC BY 4.0. NGS data comes via nflverse and carries no licence "
        "label of its own. FTN charting data is CC BY-SA 4.0: **FTN Data via nflverse** "
        "(https://ftndata.com). The FTN excerpt is capped at "
        f"{FTN_CAP} rows and modified (filtered to two games). The participation excerpt is capped at "
        f"{PART_CAP} rows and keeps five columns; its was_pressure is NGS-sourced through 2022 and "
        "FTN-sourced (CC BY-SA 4.0) from 2023, so treat 2025 values as FTN Data via nflverse.",
        "",
        "| File | Source asset | Source sha256 | Licence |",
        "| --- | --- | --- | --- |",
    ]
    for name, key, lic in FILES:
        tag, asset = ASSETS[key]
        lines.append(f"| {name} | {tag}/{asset} | {_sha[key]} | {lic} |")
    (OUT / "NOTICE.md").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
