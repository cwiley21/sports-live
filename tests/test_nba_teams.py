"""Reviewed 30-team NBA table and the ESPN / NBA.com crosswalk (14-03)."""
import dataclasses

import pytest

from src.nba_analytics.teams import (
    TEAM_INFO, TeamInfo, UnknownTeamCode, current_team_ids, espn_abbr, espn_to_nba, is_current_team,
    nba_to_espn,
)
from src.providers.sportradar.teams import NBA_TEAMS


def test_exactly_30_unique_teams():
    assert len(TEAM_INFO) == 30 == len(current_team_ids())
    assert len({t.id for t in TEAM_INFO.values()}) == 30
    assert len({t.abbr for t in TEAM_INFO.values()}) == 30
    assert len({t.name for t in TEAM_INFO.values()}) == 30
    assert all(key == t.id for key, t in TEAM_INFO.items())


def test_nba_to_espn_known_pair_and_inverse():
    assert nba_to_espn("1610612737") == "1"  # ATL
    assert espn_to_nba("1") == "1610612737"
    for reference, team in NBA_TEAMS.items():
        assert espn_to_nba(nba_to_espn(reference)) == reference
        assert nba_to_espn(espn_to_nba(team.espn_id)) == team.espn_id
    assert {espn_to_nba(i) for i in current_team_ids()} == set(NBA_TEAMS)


@pytest.mark.parametrize("bad", ["0", "31", "9999", "", "abc", "1610612737"])
def test_non_current_espn_ids_rejected(bad):
    assert not is_current_team(bad)
    with pytest.raises(UnknownTeamCode):
        espn_to_nba(bad)


def test_unknown_nba_id_rejected():
    with pytest.raises(UnknownTeamCode):
        nba_to_espn("1610612999")


def test_current_team_ids_filters_the_eight_phantoms():
    games_table_ids = set(current_team_ids()) | {str(i) for i in (31, 32, 33, 34, 35, 36, 37, 38)}
    assert len(games_table_ids) == 38
    assert games_table_ids & current_team_ids() == current_team_ids()
    assert not any(is_current_team(i) for i in games_table_ids - current_team_ids())


def test_every_row_has_display_fields():
    fields = {f.name for f in dataclasses.fields(TeamInfo)}
    assert fields == {"id", "abbr", "name", "color", "alternate_color", "logo", "logo_dark"}
    for t in TEAM_INFO.values():
        for name in fields:
            assert getattr(t, name), (t.id, name)
        assert len(t.color) == 6 and len(t.alternate_color) == 6 and not t.color.startswith("#")
        assert t.logo.startswith("https://a.espncdn.com/i/teamlogos/nba/500/")
        assert t.logo_dark.startswith("https://a.espncdn.com/i/teamlogos/nba/500-dark/")
        assert t.logo.endswith(f"/{t.abbr.lower()}.png") and t.logo_dark.endswith(f"/{t.abbr.lower()}.png")
    with pytest.raises(dataclasses.FrozenInstanceError):
        TEAM_INFO["1"].name = "x"


def test_names_match_the_sportradar_table_and_espn_abbr():
    for team in NBA_TEAMS.values():
        assert TEAM_INFO[team.espn_id].name == team.display_name
    assert espn_abbr("9") == "GS" and espn_abbr("26") == "UTAH"
