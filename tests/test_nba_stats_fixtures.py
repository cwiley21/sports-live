"""Contract tests: every captured real stats.nba.com payload parses and normalizes (plan 14-09).

These replace the plan-14-06 "ASSUMED" guesses with proof: each fixture is run through the same
required-header check (parse.result_sets_to_rows) and normalizer the production adapter uses.
No network and no database.
"""
import re
from datetime import date

import pytest

from src.nba_analytics import teams
from src.providers.stats_nba import endpoints, normalize, parse
from tests._nba_captured import CAPTURED, load, result_set

BOS = "1610612738"
TATUM = "1628369"
PCT_MAX = 1.5  # percentages must be fractions (0-1); 1.5 leaves room, a 0-100 scale would fail

# file, endpoint, MeasureType (or None)
FILES = [
    ("team_advanced.json", "leaguedashteamstats", "Advanced"),
    ("team_four_factors.json", "leaguedashteamstats", "Four Factors"),
    ("player_advanced.json", "leaguedashplayerstats", "Advanced"),
    ("lineups_team.json", "leaguedashlineups", "Advanced"),
    ("onoff_team.json", "teamplayeronoffdetails", "Advanced"),
    ("shotchart_team.json", "shotchartdetail", None),
    ("shotchart_player.json", "shotchartdetail", None),
    ("commonplayerinfo.json", "commonplayerinfo", None),
]


def _sets(filename, endpoint, measure):
    required = endpoints.ENDPOINTS[endpoint].required_sets(measure)
    return parse.result_sets_to_rows(load(filename), required)


def _pcts(rows, *keys):
    for row in rows:
        for key in keys:
            if row[key] is not None:
                assert 0 <= row[key] <= PCT_MAX, (key, row[key])


@pytest.mark.parametrize("filename,endpoint,measure", FILES)
def test_every_fixture_meets_the_required_header_contract(filename, endpoint, measure):
    sets = _sets(filename, endpoint, measure)  # raises ValueError on a missing set or header
    assert sets and all(sets[name] for name in sets), "a required result set is empty"


@pytest.mark.parametrize("filename", [f for f, _, _ in FILES] + ["derived_reference.json"])
def test_fixtures_carry_only_result_sets_no_envelope_or_credentials(filename):
    text = (CAPTURED / filename).read_text(encoding="utf-8")
    if filename != "derived_reference.json":
        assert set(load(filename)) <= {"resource", "resultSets"}
    assert not re.search(r"cookie|authorization|set-cookie|bearer|api[_-]?key", text, re.I)


def test_team_advanced():
    rows = normalize.normalize_team_advanced(_sets("team_advanced.json", "leaguedashteamstats", "Advanced"))
    assert len(rows) == 30 and {r["kind"] for r in rows} == {"team_advanced"}
    for r in rows:
        assert re.fullmatch(r"\d+", r["nba_team_id"])
        teams.nba_to_espn(r["nba_team_id"])  # all 30 ids are in the reviewed crosswalk
        assert all(r[k] is not None for k in ("off_rating", "def_rating", "net_rating", "pace", "poss"))
    _pcts(rows, "efg_pct", "ts_pct", "tov_pct")
    assert len({r["nba_team_id"] for r in rows}) == 30


def test_team_four_factors():
    rows = normalize.normalize_team_four_factors(
        _sets("team_four_factors.json", "leaguedashteamstats", "Four Factors"))
    assert len(rows) == 30
    assert all(r["opp_efg_pct"] is not None and r["opp_tov_pct"] is not None for r in rows)
    _pcts(rows, "opp_efg_pct", "opp_tov_pct")


def test_player_advanced():
    rows = normalize.normalize_player_advanced(
        _sets("player_advanced.json", "leaguedashplayerstats", "Advanced"))
    assert len(rows) == 30 and {r["kind"] for r in rows} == {"player_advanced"}
    assert all(re.fullmatch(r"\d+", r["nba_player_id"]) and r["name"] for r in rows)
    _pcts(rows, "ts_pct", "efg_pct", "usg_pct", "ast_pct", "tov_pct")
    assert any(r["usg_pct"] is not None for r in rows)
    # The player feed sends TM_TOV_PCT in percentage points (6.1 = 6.1%); normalize makes it 0.061.
    raw = {str(r["PLAYER_ID"]): r["TM_TOV_PCT"] for r in result_set("player_advanced.json", "LeagueDashPlayerStats")}
    assert max(raw.values()) > PCT_MAX  # the raw scale really is points, so the conversion is needed
    by_id = {r["nba_player_id"]: r for r in rows}
    assert by_id["1630639"]["tov_pct"] == pytest.approx(raw["1630639"] / 100)


def test_lineups_are_five_man_groups_of_one_team():
    rows = normalize.normalize_lineups(_sets("lineups_team.json", "leaguedashlineups", "Advanced"))
    assert len(rows) == 40
    assert {r["nba_team_id"] for r in rows} == {BOS}
    assert all(len(r["player_ids"]) == 5 for r in rows)  # GROUP_ID "-id-id-id-id-id-"
    assert all(r["net_rating"] is not None for r in rows[:5])


def test_onoff_joins_on_and_off_court_per_player():
    sets = _sets("onoff_team.json", "teamplayeronoffdetails", "Advanced")
    rows = normalize.normalize_onoff(sets, team_id=BOS)
    assert len(rows) == 21 and {r["nba_team_id"] for r in rows} == {BOS}
    assert all(r["on_net"] is not None and r["off_net"] is not None for r in rows)
    assert all(r["on_min"] is not None and r["off_min"] is not None for r in rows)


@pytest.mark.parametrize("filename", ["shotchart_team.json", "shotchart_player.json"])
def test_shots_and_league_zones(filename):
    sets = _sets(filename, "shotchartdetail", None)
    shots = normalize.normalize_shots(sets)
    assert len(shots) == 200 and {r["kind"] for r in shots} == {"shot"}
    assert all(r["loc_x"] is not None and r["loc_y"] is not None and r["distance_ft"] is not None for r in shots)
    assert all(isinstance(r["made"], bool) for r in shots)
    assert {r["nba_team_id"] for r in shots} == {BOS}
    zones = normalize.normalize_shot_league_zone(sets)
    assert zones and all(z["fga"] and 0 <= z["fg_pct"] <= 1 for z in zones)


def test_team_shot_chart_with_player_id_zero_returns_whole_team_shots():
    """Assumption A1 (resolved): TeamID + PlayerID=0 gives every player's shots, not an empty set."""
    shots = normalize.normalize_shots(_sets("shotchart_team.json", "shotchartdetail", None))
    assert len({r["nba_player_id"] for r in shots}) > 1


def test_player_shot_chart_is_one_player():
    shots = normalize.normalize_shots(_sets("shotchart_player.json", "shotchartdetail", None))
    assert {r["nba_player_id"] for r in shots} == {TATUM}


def test_commonplayerinfo_yields_birthdate_position_and_team():
    rows = normalize.normalize_player_info(_sets("commonplayerinfo.json", "commonplayerinfo", None))
    assert len(rows) == 1
    row = rows[0]
    assert row["nba_player_id"] == TATUM and row["name"] == "Jayson Tatum"
    assert row["birthdate"] == date(1998, 3, 3)  # BIRTHDATE arrives as "1998-03-03T00:00:00"
    assert row["position"] and row["nba_team_id"] == BOS


def test_no_assumed_markers_remain_in_the_adapter_modules():
    from pathlib import Path

    root = Path(endpoints.__file__).parent
    for name in ("endpoints.py", "normalize.py"):
        assert "ASSUMED until plan 14-09" not in (root / name).read_text(encoding="utf-8"), name
    # sanity: the raw on/off set names we rely on are really in the capture
    assert result_set("onoff_team.json", "PlayersOnCourtTeamPlayerOnOffDetails")
