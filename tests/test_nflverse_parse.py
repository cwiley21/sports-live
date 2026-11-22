"""Tests for src.nflverse.teams and src.nflverse.parse."""

import csv
import gzip
from pathlib import Path

import pytest

from src.nflverse.teams import (
    NFL_TEAM_ESPN_ID,
    TEAM_INFO,
    UnknownTeamCode,
    resolve_team,
    team_info,
)

FIX = Path(__file__).parent / "fixtures" / "nflverse"


def _read(name):
    path = FIX / name
    opener = gzip.open if name.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def test_team_aliases():
    assert resolve_team("LA") == resolve_team("LAR") == "14"
    assert resolve_team("WAS") == resolve_team("WSH") == "28"


def test_team_basic_ids():
    assert resolve_team("LV") == "13"
    assert resolve_team("LAC") == "24"
    assert resolve_team("ATL") == "1"
    assert resolve_team("BUF") == "2"


def test_team_distinct_and_historical():
    assert len(set(NFL_TEAM_ESPN_ID.values())) == 32
    for code, want in (("SD", "24"), ("OAK", "13"), ("STL", "14")):
        assert resolve_team(code, historical=True) == want
        with pytest.raises(UnknownTeamCode):
            resolve_team(code)


def test_team_unknown_code():
    assert issubclass(UnknownTeamCode, ValueError)
    with pytest.raises(UnknownTeamCode):
        resolve_team("XYZ")


def test_team_fixture_codes_resolve():
    codes = set()
    for name in ("pbp_2025_excerpt.csv.gz", "pbp_2016_excerpt.csv.gz"):
        for r in _read(name):
            for col in ("home_team", "away_team", "posteam", "defteam"):
                if r[col] and r[col] != "NA":
                    codes.add(r[col])
    for name in ("ngs_passing_excerpt.csv", "ngs_receiving_excerpt.csv",
                 "ngs_rushing_excerpt.csv"):
        codes |= {r["team_abbr"] for r in _read(name) if r["team_abbr"]}
    for r in _read("games_excerpt.csv"):
        codes |= {r["home_team"], r["away_team"]}
    assert codes
    for c in codes:
        resolve_team(c, historical=True)


def test_team_info_shape():
    keys = {"id", "abbr", "name", "color", "alternate_color", "logo", "logo_dark"}
    assert set(team_info("14")) == keys
    assert team_info("14")["abbr"] == "LAR"
    assert team_info("28")["abbr"] == "WSH"
    assert len(TEAM_INFO) == 32
    for info in TEAM_INFO.values():
        for k in ("name", "abbr", "color", "logo"):
            assert info[k]
    with pytest.raises(UnknownTeamCode):
        team_info("999")


def test_team_no_orphan_ids():
    assert set(NFL_TEAM_ESPN_ID.values()) <= set(TEAM_INFO)


def test_team_ids_match_espn_fixtures():
    import json

    seen = {}

    def walk(o):
        if isinstance(o, dict):
            if "abbreviation" in o and "id" in o and (o.get("logo") or o.get("color")):
                seen[o["id"]] = o["abbreviation"]
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    for name in ("espn_nfl_scoreboard.json", "espn_nfl_summary_pre.json"):
        walk(json.loads((FIX.parent / name).read_text(encoding="utf-8")))
    assert len(seen) >= 10
    for tid, abbr in seen.items():
        assert team_info(tid)["abbr"] == abbr


# ---- parser ----
import gzip as _gzip  # noqa: E402

from src.nflverse import columns as COL  # noqa: E402
from src.nflverse.parse import (  # noqa: E402
    DuplicateKey,
    HeaderDrift,
    ParseReport,
    parse_ftn,
    parse_games,
    parse_ngs,
    parse_pbp,
    parse_players,
    parse_stats,
    stats_wanted,
    stream_rows,
)

PBP25 = FIX / "pbp_2025_excerpt.csv.gz"


def test_stream_rows_keys_and_nulls():
    rows = list(stream_rows(PBP25, COL.PBP_COLUMNS))
    assert rows and len(COL.PBP_COLUMNS) == 53
    assert set(rows[0]) == set(COL.PBP_COLUMNS)
    assert all(v != "NA" and v != "" for r in rows for v in r.values())
    assert any(v is None for r in rows for v in r.values())


def test_header_drift_names_column(tmp_path):
    p = tmp_path / "x.csv"
    p.write_text("a,b\n1,2\n", encoding="utf-8")
    with pytest.raises(HeaderDrift, match="epa"):
        list(stream_rows(p, ["a", "epa"]))
    assert issubclass(HeaderDrift, ValueError)


def test_parse_pbp_types_and_duplicates():
    rep = ParseReport()
    plays = list(parse_pbp(stream_rows(PBP25, COL.PBP_COLUMNS), rep))
    assert rep.rows == len(plays)
    p = plays[0]
    assert isinstance(p["play_id"], int) and isinstance(p["season"], int)
    assert p["season_type"] in ("REG", "POST")
    assert p["game_date"] is None or hasattr(p["game_date"], "year")
    raw = list(stream_rows(PBP25, COL.PBP_COLUMNS))
    with pytest.raises(DuplicateKey):
        list(parse_pbp(raw + [raw[0]]))


def test_cpoe_not_rescaled():
    raw = [r for r in stream_rows(PBP25, COL.PBP_COLUMNS) if r["cpoe"] is not None]
    assert raw
    out = list(parse_pbp(raw[:1]))
    assert out[0]["cpoe"] == pytest.approx(float(raw[0]["cpoe"]))


def test_parse_ftn_out_of_range():
    cols = COL.FTN_COLUMNS
    base = {c: "1" for c in cols}
    base["nflverse_game_id"] = "g"
    rows = [dict(base, nflverse_play_id="1", n_blitzers="52"),
            dict(base, nflverse_play_id="2", n_blitzers="3")]
    rep = ParseReport()
    out = list(parse_ftn(rows, rep))
    assert out[0]["n_blitzers"] is None and out[1]["n_blitzers"] == 3
    assert rep.ftn_out_of_range == 1


def test_parse_ftn_fixture_booleans():
    out = list(parse_ftn(stream_rows(FIX / "ftn_charting_2025_excerpt.csv", COL.FTN_COLUMNS)))
    assert out and {r["is_rpo"] for r in out} <= {0, 1, None}


def test_parse_stats_ngs_games_players():
    week = list(parse_stats(
        stream_rows(FIX / "stats_player_week_2025_excerpt.csv", stats_wanted("week")),
        "REG", "week"))
    assert week and week[0]["week"] >= 1 and week[0]["gsis_id"]
    reg = list(parse_stats(
        stream_rows(FIX / "stats_player_reg_2025_excerpt.csv", stats_wanted("season")),
        "REG", "season"))
    assert reg and {r["week"] for r in reg} == {0}
    ngs = list(parse_ngs(stream_rows(FIX / "ngs_passing_excerpt.csv",
                                     COL.NGS_COLUMNS_PASSING), "passing"))
    assert ngs and ngs[0]["family"] == "passing" and 0 in {r["week"] for r in ngs}
    games = list(parse_games(stream_rows(FIX / "games_excerpt.csv", COL.GAMES_COLUMNS)))
    assert {g["season_type"] for g in games} <= {"REG", "POST"}
    assert any(g["season"] == 2016 for g in games)
    players = list(parse_players(stream_rows(FIX / "players_excerpt.csv",
                                             COL.PLAYERS_COLUMNS)))
    assert players and players[0]["gsis_id"]


def test_game_type_mapping():
    base = {c: None for c in COL.GAMES_COLUMNS}
    base.update(game_id="g", season="2025", week="19", home_team="SD", away_team="OAK")
    for gt, want in (("REG", "REG"), ("WC", "POST"), ("DIV", "POST"),
                     ("CON", "POST"), ("SB", "POST")):
        g = list(parse_games([dict(base, game_type=gt)]))[0]
        assert g["season_type"] == want
    assert g["home_team"] == "LAC" and g["away_team"] == "LV"
    with pytest.raises(ValueError):
        list(parse_games([dict(base, game_type="XX")]))


def test_gz_plain_and_nonfinite(tmp_path):
    text = "a,b\n1,inf\n2,nan\n3,NA\n4,\n5,2.5\n"
    plain = tmp_path / "p.csv"
    plain.write_text(text, encoding="utf-8")
    gz = tmp_path / "p.csv.gz"
    gz.write_bytes(_gzip.compress(text.encode()))
    from src.nflverse.parse import _num
    for path in (plain, gz):
        rows = list(stream_rows(path, ["a", "b"]))
        assert [_num(r["b"]) for r in rows] == [None, None, None, None, 2.5]


def test_decompression_cap(tmp_path, monkeypatch):
    from src.config.settings import settings
    gz = tmp_path / "big.csv.gz"
    gz.write_bytes(_gzip.compress(b"a\n" + b"1\n" * 5000))
    monkeypatch.setattr(settings, "nflverse_max_decompressed_bytes", 100)
    with pytest.raises(ValueError):
        list(stream_rows(gz, ["a"]))


def test_parse_stats_skips_rows_without_player_id():
    rows = [
        {"season": "2025", "season_type": "REG", "player_id": None, "recent_team": "BAL"},
        {"season": "2025", "season_type": "REG", "player_id": "00-0001", "recent_team": "BAL"},
    ]
    out = list(parse_stats(rows, "REG", "season"))
    assert [r["gsis_id"] for r in out] == ["00-0001"]
