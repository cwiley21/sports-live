"""Pure parsing layer for nflverse CSV / CSV.GZ files (stdlib only)."""

from __future__ import annotations

import csv
import gzip
import io
import math
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from src.config.settings import settings
from src.nflverse import columns as C
from src.nflverse.teams import HISTORICAL_ALIASES, normalise_abbr, resolve_team

_NULLS = {"", "NA"}
FTN_BLITZ_MAX = 11
PARTICIPATION_RUSHERS_MAX = 11
# nflverse publishes `gametime` as Eastern clock time for every game, whatever the venue.
NFLVERSE_GAMETIME_TZ = "America/New_York"


class HeaderDrift(ValueError):
    """Required column missing from a file header."""


class DuplicateKey(ValueError):
    """Repeated primary key within one file."""


@dataclass
class ParseReport:
    rows: int = 0
    nulls_by_column: dict[str, int] = field(default_factory=dict)
    ftn_out_of_range: int = 0
    participation_rushers_out_of_range: int = 0
    skipped: int = 0


class _CappedReader(io.RawIOBase):
    """Wrap a binary stream and fail once more than `cap` bytes are read."""

    def __init__(self, raw, cap: int):
        self._raw, self._cap, self._n = raw, cap, 0

    def readable(self):
        return True

    def readinto(self, b):
        data = self._raw.read(len(b))
        self._n += len(data)
        if self._n > self._cap:
            raise ValueError("decompressed size cap exceeded")
        b[: len(data)] = data
        return len(data)


def open_text(path):
    """Open a .csv or .csv.gz as text, capping decompressed bytes for gzip."""
    p = Path(path)
    if p.suffix == ".gz":
        cap = int(settings.nflverse_max_decompressed_bytes)
        gz = gzip.open(p, "rb")
        capped = io.BufferedReader(_CappedReader(gz, cap))
        return io.TextIOWrapper(capped, encoding="utf-8", newline="")
    return open(p, encoding="utf-8", newline="")


def stream_rows(path, wanted: Iterable[str]) -> Iterator[dict]:
    """Yield dicts holding exactly `wanted` columns; '' and 'NA' become None."""
    wanted = tuple(wanted)
    with open_text(path) as fh:
        reader = csv.reader(fh)
        header = next(reader, None) or []
        index = {name: i for i, name in enumerate(header)}
        for col in wanted:
            if col not in index:
                raise HeaderDrift(f"missing column {col!r} in {Path(path).name}")
        pos = [index[c] for c in wanted]
        for rec in reader:
            if not rec:
                continue
            out = {}
            for col, i in zip(wanted, pos):
                v = rec[i] if i < len(rec) else ""
                out[col] = None if v in _NULLS else v
            yield out


def _num(value, kind="float"):
    """Convert to int/float; None for empty, NA, unparsable or non-finite."""
    if value is None or value in _NULLS:
        return None
    if isinstance(value, str):
        v = value.strip()
        if v.upper() == "TRUE":
            v = "1"
        elif v.upper() == "FALSE":
            v = "0"
    else:
        v = value
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f):
        return None
    return int(f) if kind == "int" else f


def _date(value):
    if not value:
        return None
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(value[:19], fmt)
        except ValueError:
            continue
    return None


def _team(value, historical=False):
    """Validate a team code (raises UnknownTeamCode) and return the display code."""
    if value is None:
        return None
    resolve_team(value, historical=historical)
    code = normalise_abbr(value)
    return HISTORICAL_ALIASES.get(code, code) if historical else code


_PBP_INT = {
    "play_id", "season", "week", "qtr", "down", "ydstogo", "success", "pass_attempt",
    "rush_attempt", "sack", "qb_dropback", "qb_scramble", "qb_spike", "qb_kneel",
    "two_point_attempt", "complete_pass", "touchdown", "interception", "fumble_lost",
    "shotgun", "no_huddle", "fixed_drive", "third_down_converted", "third_down_failed",
}
_PBP_FLOAT = {
    "yardline_100", "game_seconds_remaining", "score_differential", "epa", "qb_epa",
    "cpoe", "air_yards", "yards_gained", "xpass", "pass_oe", "wpa", "wp",
    "half_seconds_remaining",
}
_PBP_TEAMS = ("home_team", "away_team", "posteam", "defteam")


def _count_nulls(report, key, value):
    if value is None and report is not None:
        report.nulls_by_column[key] = report.nulls_by_column.get(key, 0) + 1


def parse_pbp(rows, report: ParseReport | None = None) -> Iterator[dict]:
    """Typed play dicts keyed by NflversePlay columns. CPOE stays in percentage points."""
    seen: set[tuple] = set()
    for r in rows:
        out = {}
        for col in C.PBP_COLUMNS:
            v = r.get(col)
            if col in _PBP_INT:
                v = _num(v, "int")
            elif col in _PBP_FLOAT:
                v = _num(v)
            elif col == "game_date":
                v = _date(v)
            elif col in _PBP_TEAMS:
                v = _team(v)
            out[col] = v
            _count_nulls(report, col, v)
        out["season_type"] = "POST" if str(out["season_type"]).upper() == "POST" else "REG"
        key = (out["game_id"], out["play_id"])
        if key in seen:
            raise DuplicateKey(f"duplicate play {key}")
        seen.add(key)
        if report is not None:
            report.rows += 1
        yield out


def parse_ftn(rows, report: ParseReport | None = None) -> Iterator[dict]:
    """FTN rows keyed by NflverseFtnPlay columns; n_blitzers outside 0..11 becomes None."""
    seen: set[tuple] = set()
    for r in rows:
        out = {
            "game_id": r["nflverse_game_id"],
            "play_id": _num(r["nflverse_play_id"], "int"),
            "season": _num(r["season"], "int"),
            "week": _num(r["week"], "int"),
        }
        for col in ("n_blitzers", "n_pass_rushers", "is_play_action", "is_screen_pass",
                    "is_rpo", "is_no_huddle", "n_defense_box"):
            out[col] = _num(r.get(col), "int")
        for col in ("starting_hash", "qb_location"):
            out[col] = r.get(col) or None
        for guarded in ("n_blitzers", "n_pass_rushers", "n_defense_box"):
            gv = out[guarded]
            if gv is not None and not 0 <= gv <= FTN_BLITZ_MAX:
                out[guarded] = None
                if report is not None:
                    report.ftn_out_of_range += 1
        key = (out["game_id"], out["play_id"])
        if key in seen:
            raise DuplicateKey(f"duplicate FTN play {key}")
        seen.add(key)
        if report is not None:
            report.rows += 1
        yield out


_BOOL_TRUE = {"1", "TRUE", "true"}
_BOOL_FALSE = {"0", "FALSE", "false"}
_GAME_ID_SEASON = re.compile(r"^(\d{4})_")


def _was_pressure(v) -> int | None:
    if v is None or v in _NULLS:
        return None
    if v in _BOOL_TRUE:
        return 1
    if v in _BOOL_FALSE:
        return 0
    raise ValueError(f"unexpected was_pressure value {v!r}")


def _text_or_none(v) -> str | None:
    return None if v is None or v in _NULLS else v


def _rusher_count(v, report: ParseReport | None) -> int | None:
    n = _num(v, "int")
    if n is not None and not 0 <= n <= PARTICIPATION_RUSHERS_MAX:
        if report is not None:
            report.participation_rushers_out_of_range += 1
        return None
    return n


def parse_participation(rows, report: ParseReport | None = None) -> Iterator[dict]:
    """Participation rows keyed by NflverseParticipation columns; null stays null;
    rusher count outside 0..11 becomes null."""
    seen: set[tuple] = set()
    for r in rows:
        gid = r["nflverse_game_id"]
        m = _GAME_ID_SEASON.match(gid or "")
        if not m:
            raise ValueError(f"participation game id without a 4-digit season prefix: {gid!r}")
        play_id = _num(r["play_id"], "int")
        if play_id is None:
            raise ValueError("participation row without a play_id")
        out = {
            "nflverse_game_id": gid,
            "play_id": play_id,
            "season": int(m.group(1)),
            "route": _text_or_none(r.get("route")),
            "was_pressure": _was_pressure(r.get("was_pressure")),
            "defense_coverage_type": _text_or_none(r.get("defense_coverage_type")),
            "number_of_pass_rushers": _rusher_count(r.get("number_of_pass_rushers"), report),
            "defense_man_zone_type": _text_or_none(r.get("defense_man_zone_type")),
        }
        for col in ("route", "was_pressure", "defense_coverage_type",
                    "number_of_pass_rushers", "defense_man_zone_type"):
            _count_nulls(report, col, out[col])
        key = (gid, play_id)
        if key in seen:
            raise DuplicateKey(f"duplicate participation play {key}")
        seen.add(key)
        if report is not None:
            report.rows += 1
        yield out


_STATS_NUM = (
    "targets", "receptions", "receiving_air_yards", "target_share", "air_yards_share",
    "wopr", "passing_epa", "passing_cpoe", "rushing_epa", "receiving_epa", "attempts",
    "carries", "passing_yards", "passing_tds", "rushing_yards", "receiving_yards",
)


def stats_wanted(week_mode: str) -> tuple[str, ...]:
    """Columns to request: season files carry no week column."""
    if week_mode == "week":
        return C.STATS_COLUMNS
    # The season-level files name the team column `recent_team` and carry no week.
    return tuple("recent_team" if c == "team" else c for c in C.STATS_COLUMNS if c != "week")


def parse_stats(rows, season_type: str, week_mode: str) -> Iterator[dict]:
    """Rows for NflversePlayerStat. week_mode 'season' stores week 0; 'week' keeps the row week."""
    if week_mode not in ("season", "week"):
        raise ValueError(f"bad week_mode {week_mode!r}")
    st = "POST" if str(season_type).upper() == "POST" else "REG"
    for r in rows:
        if not r.get("player_id"):
            continue  # published files carry a few rows without a player id; they cannot be keyed
        out = {
            "season": _num(r["season"], "int"),
            "season_type": st,
            "week": 0 if week_mode == "season" else _num(r.get("week"), "int"),
            "gsis_id": r["player_id"],
            "team": _team(r.get("team") or r.get("recent_team")),
            "position": r.get("position"),
        }
        for col in _STATS_NUM:
            out[col] = _num(r.get(col))
        yield out


_NGS_COLS = {
    "passing": C.NGS_COLUMNS_PASSING,
    "receiving": C.NGS_COLUMNS_RECEIVING,
    "rushing": C.NGS_COLUMNS_RUSHING,
}
_NGS_VALUES = {
    "passing": ("attempts", "avg_time_to_throw"),
    "receiving": ("targets", "receptions", "avg_separation", "avg_yac_above_expectation"),
    "rushing": ("rush_attempts", "rush_yards_over_expected_per_att"),
}


def ngs_wanted(family: str) -> tuple[str, ...]:
    return _NGS_COLS[family]


def parse_ngs(rows, family: str) -> Iterator[dict]:
    """Rows for NflverseNgs; week 0 season rows are kept as 0."""
    if family not in _NGS_COLS:
        raise ValueError(f"bad NGS family {family!r}")
    for r in rows:
        out = {
            "family": family,
            "season": _num(r["season"], "int"),
            "season_type": "POST" if str(r["season_type"]).upper() == "POST" else "REG",
            "week": _num(r["week"], "int") or 0,
            "gsis_id": r["player_gsis_id"],
            "position": r.get("player_position"),
            "team": _team(r.get("team_abbr")),
        }
        for col in _NGS_VALUES[family]:
            out[col] = _num(r.get(col))
        yield out


def parse_players(rows) -> Iterator[dict]:
    for r in rows:
        if not r["gsis_id"]:
            continue
        yield {
            "gsis_id": r["gsis_id"],
            "name": r["display_name"],
            "position": r["position"],
            "position_group": r["position_group"],
            "latest_team": r["latest_team"],
            "espn_id": r["espn_id"],
            "birth_date": r["birth_date"],
            "last_season": _num(r["last_season"], "int"),
        }


def _game_type(value) -> str:
    v = str(value).upper()
    if v == "REG":
        return "REG"
    if v in ("WC", "DIV", "CON", "SB"):
        return "POST"
    raise ValueError(f"unknown game_type {value!r}")


def _kickoff_utc(gameday, gametime):
    """Timezone-aware UTC kickoff from the schedule date and the Eastern clock time.

    Returns None when either part is missing or malformed: a kickoff is never invented. zoneinfo
    applies the right UTC offset for the date (EDT is UTC-4, EST is UTC-5).
    """
    if gameday is None or not gametime:
        return None
    try:
        hh, mm = str(gametime).strip().split(":")[:2]
        hour, minute = int(hh), int(mm)
        local = gameday.replace(hour=hour, minute=minute, second=0, microsecond=0,
                                tzinfo=ZoneInfo(NFLVERSE_GAMETIME_TZ))
    except (ValueError, TypeError):
        return None
    return local.astimezone(timezone.utc)


def parse_games(rows) -> Iterator[dict]:
    # The line columns (spread, total, moneylines) are intentionally NOT part of
    # jobs.games_fingerprint: lines do not feed the team rollups, so a line-only change must not
    # trigger a rollup rebuild. The digest check of the `ref` asset still re-imports the file.
    for r in rows:
        gameday = _date(r["gameday"])
        spread_line = _num(r["spread_line"])
        yield {
            "game_id": r["game_id"],
            "season": _num(r["season"], "int"),
            "season_type": _game_type(r["game_type"]),
            "week": _num(r["week"], "int"),
            "gameday": gameday,
            "home_team": _team(r["home_team"], historical=True),
            "away_team": _team(r["away_team"], historical=True),
            "home_score": _num(r["home_score"], "int"),
            "away_score": _num(r["away_score"], "int"),
            "espn": r["espn"],
            "gametime": r["gametime"],
            "kickoff_utc": _kickoff_utc(gameday, r["gametime"]),
            # nflverse: spread_line > 0 means the HOME team is favored. Our convention is the
            # home-side handicap (negative when home is favored): home_spread = -spread_line.
            # This is the ONLY sign flip (R-08).
            "spread_line": spread_line,
            "home_spread": -spread_line if spread_line is not None else None,
            "total_line": _num(r["total_line"]),
            "home_moneyline": _num(r["home_moneyline"], "int"),
            "away_moneyline": _num(r["away_moneyline"], "int"),
            "roof": r["roof"],
            "surface": r["surface"],
            "stadium_id": r["stadium_id"],
            "div_game": _num(r["div_game"], "int"),
            "home_rest": _num(r["home_rest"], "int"),
            "away_rest": _num(r["away_rest"], "int"),
        }
