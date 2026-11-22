"""Phase 13: reviewed NBA team table."""

import pytest

from src.providers.sportradar import teams
from src.providers.sportradar.teams import (
    NBA_TEAMS,
    UnknownTeamCode,
    all_espn_ids,
    resolve_by_alias,
    resolve_by_reference,
    team_display,
    verify_pair,
)


def test_thirty_unique_rows():
    assert len(NBA_TEAMS) == 30
    ids = [t.espn_id for t in NBA_TEAMS.values()]
    assert len(set(ids)) == 30
    assert set(ids) == {str(i) for i in range(1, 31)}
    assert all_espn_ids() == frozenset(ids)
    assert len({t.sr_alias for t in NBA_TEAMS.values()}) == 30


def test_every_team_resolves_both_ways():
    for ref, team in NBA_TEAMS.items():
        assert resolve_by_reference(ref) == team.espn_id
        assert resolve_by_alias(team.sr_alias) == team.espn_id
        assert verify_pair(ref, team.sr_alias) == team.espn_id


def test_known_values():
    assert resolve_by_reference("1610612748") == "14"
    assert resolve_by_alias("MIA") == "14"
    assert resolve_by_alias(" gsw ") == "9"
    assert team_display("14") == ("Miami Heat", "MIA")


@pytest.mark.parametrize("alias", ["GS", "NY", "NO", "SA", "UTAH", "WSH"])
def test_espn_style_aliases_rejected(alias):
    with pytest.raises(UnknownTeamCode):
        resolve_by_alias(alias)


def test_unknown_values_raise():
    with pytest.raises(UnknownTeamCode):
        resolve_by_reference("999")
    with pytest.raises(UnknownTeamCode):
        resolve_by_alias("")
    with pytest.raises(UnknownTeamCode):
        team_display("99")


def test_disagreeing_pair_raises():
    with pytest.raises(UnknownTeamCode):
        verify_pair("1610612748", "BOS")


def test_package_exposes_team_table():
    # 13-01 shipped the package without register(); 13-06 added it deliberately,
    # so only the shared team table identity is asserted here.
    from src.providers import sportradar

    assert callable(sportradar.register)
    assert teams.NBA_TEAMS is NBA_TEAMS
