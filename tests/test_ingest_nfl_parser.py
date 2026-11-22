import json
from datetime import date
from pathlib import Path

import pytest

from src.ingest.sports import get_parser

FIX = Path(__file__).parent / "fixtures" / "ingest"
P = get_parser("nfl")


@pytest.fixture(scope="module")
def summary():
    return json.loads((FIX / "nfl_summary_final.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def lines(summary):
    return P.parse_boxscore_players(summary)


def by_name(lines, name):
    m = [l for l in lines if l.name == name]
    assert len(m) == 1, f"{name}: {len(m)} rows"
    return m[0]


def test_merging_rb_single_row(lines):
    ids = [l.espn_player_id for l in lines]
    assert len(ids) == len(set(ids))
    t = by_name(lines, "Bucky Irving").typed
    assert t["rush_att"] == 21 and t["rush_yds"] == 165
    assert t["rec"] == 2 and t["rec_yds"] == 10
    assert "pass_att" not in t


def test_qb_split(lines):
    t = by_name(lines, "Dak Prescott").typed
    assert t["pass_cmp"] == 24 and t["pass_att"] == 42 and t["pass_cmp"] <= t["pass_att"]
    assert t["pass_yds"] == 316  # gross
    j = by_name(lines, "Jalon Daniels").typed
    assert (j["pass_sacks"], j["pass_sack_yds"]) == (1, 11)


def test_kicker_split(lines):
    t = by_name(lines, "Chase McLaughlin").typed
    assert (t["kick_fgm"], t["kick_fga"], t["kick_xpm"], t["kick_xpa"], t["kick_pts"]) == (1, 1, 3, 3, 6)


def test_starter_and_ff_none(lines):
    assert lines
    for l in lines:
        assert l.starter is None and l.position_abbr is None and not l.did_not_play
        assert "def_ff" not in l.typed


def test_return_and_punt_raw_only(lines):
    raws = {k for l in lines for k in l.raw}
    assert {"kickReturns", "puntReturns", "punting"} <= raws
    assert not any(k.startswith(("kr_", "pr_", "punt")) for l in lines for k in l.typed)


def test_team_rows(summary):
    teams = P.parse_team_stats(summary)
    assert len(teams) == 2
    assert {t.home_away for t in teams} == {"home", "away"}
    a, b = teams
    assert a.points_for == b.points_against and b.points_for == a.points_against
    for t in teams:
        assert isinstance(t.typed["top_seconds"], int)
    net = {t.team_abbr: t.typed["pass_yds"] for t in teams}
    raw_net = {t.team_abbr: int(t.raw["netPassingYards"]) for t in teams}
    assert net == raw_net
    assert "thirdDownEff" in teams[0].raw


def test_game(summary):
    g = P.parse_game(summary)
    assert g.sport == "nfl" and g.week == 5 and g.completed and g.status_name == "STATUS_FINAL"


def test_injuries(summary):
    inj = P.parse_summary_injuries(summary)
    assert inj and {"team_id", "athlete_id", "status"} <= set(inj[0])


def test_roster():
    r = json.loads((FIX / "nfl_roster.json").read_text(encoding="utf-8"))
    out = P.parse_roster(r, "6", "DAL")
    ps = [e for e in out if e.on_practice_squad]
    assert len(ps) == 12 and all(e.roster_status == "active" for e in ps)
    assert any(not e.on_practice_squad for e in out)
    ir = [e for e in out if e.roster_status == "ir"]
    assert ir and not any(e.on_practice_squad for e in ir)


def test_seasons():
    assert P.season_label(2023) == "2023"
    assert P.season_range(5, 2026) == [2026, 2025, 2024, 2023, 2022]
    assert P.current_espn_year(date(2026, 10, 20)) == 2026
    assert P.current_espn_year(date(2027, 2, 1)) == 2026
    assert P.current_espn_year(date(2027, 3, 1)) == 2027


def test_include_event():
    assert not P.include_event(3, 4)
    assert P.include_event(3, 5)
    assert P.include_event(3, 1)
    assert P.include_event(1, 2)
    assert P.include_event(2, 18)
    assert not P.include_event(4, 1)
