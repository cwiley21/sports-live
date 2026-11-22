"""Lineup and shot reads (src/nba_analytics/read_extras.py) on the throwaway Postgres database.

Nothing here commits: the pg_session fixture rolls back, so each test starts clean. No network.
"""
import pytest
from sqlalchemy import insert

from src.models import Player, ProviderIdLink
from src.nba_analytics import read_extras as rx
from src.nba_analytics.models import NbaLineupSeason, NbaShot, NbaShotLeagueZone
from tests.test_nba_read_windows import NOW, SEASON, add_player, put_value

BOS_NBA, BOS_ESPN = "1610612738", "2"
MIA_NBA = "1610612748"
TATUM_NBA = "1628369"


def link_player(db, nba_id, espn_id, status="auto"):
    db.add(ProviderIdLink(provider="nba_stats", sport="nba", entity_type="player", provider_key=nba_id,
                          internal_key=f"espn:{espn_id}", status=status, match_rule="exact_profile"))
    db.flush()


def add_lineup(db, group_id, minutes, *, team=BOS_NBA, ids=None, names=None, season=SEASON, season_type=2,
               net=5.0, off=115.0, dfn=110.0, poss=None):
    ids = ids or [f"{group_id}{i}" for i in range(1, 6)]
    db.add(NbaLineupSeason(
        season=season, season_type=season_type, nba_team_id=team, group_id=group_id, player_ids=ids,
        group_name=names or " - ".join(f"P. {i}" for i in ids), minutes=minutes, gp=10, poss=poss,
        off_rating=off, def_rating=dfn, net_rating=net, fetched_at=NOW))
    db.flush()


def add_shots(db, person, zone, made, missed, *, team=BOS_NBA, season=SEASON, season_type=2, start=0):
    rows = []
    for i in range(made + missed):
        rows.append({"season": season, "season_type": season_type, "game_id": f"G{start + i}",
                     "game_event_id": start + i, "nba_player_id": person, "nba_team_id": team,
                     "loc_x": i % 200 - 100, "loc_y": i % 300, "made": i < made, "shot_type": "2PT",
                     "zone_basic": zone})
    if rows:
        db.execute(insert(NbaShot), rows)
        db.flush()


def add_league(db, zone, fga, fgm, *, season=SEASON, season_type=2):
    db.add(NbaShotLeagueZone(season=season, season_type=season_type, zone_basic=zone, fga=fga, fgm=fgm,
                             fg_pct=fgm / fga, fetched_at=NOW))
    db.flush()


# ------------------------------------------------------------------ constants

def test_constants_and_zone_allowlist():
    assert rx.MIN_LINEUP_MINUTES == 20 and rx.LINEUP_LIMIT == 5 and rx.MAX_SHOT_POINTS == 2500
    assert rx.ZONE_ORDER[0] == "Restricted Area" and rx.ZONE_ORDER[-1] == "Backcourt"
    assert rx.check_zone("Mid-Range") == "Mid-Range"
    with pytest.raises(ValueError):
        rx.check_zone("Mid-Range'; DROP TABLE nba_shot;--")
    assert not hasattr(rx, "team_shot_points")  # a team has no points function


# ------------------------------------------------------------------ lineups

def test_lineups(pg_session):
    db = pg_session
    for i, minutes in enumerate((100.0, 90.0, 80.0, 70.0, 60.0, 50.0)):
        add_lineup(db, f"L{i}", minutes, net=float(i))
    add_lineup(db, "SHORT", 19.9)                                      # below 20 minutes
    add_lineup(db, "FOUR", 200.0, ids=["a", "b", "c", "d"])            # not a five-man group
    add_lineup(db, "OTHER", 300.0, team=MIA_NBA)                       # another team
    add_lineup(db, "POSTSEASON", 400.0, season_type=3)                 # another season type
    put_value(db, "team_net_rating", "nba_stats", BOS_ESPN, 7.5, None, entity_type="team")
    rows = rx.team_lineups(db, BOS_ESPN, SEASON, "REG")
    assert [r["group_id"] for r in rows] == ["L0", "L1", "L2", "L3", "L4"]
    assert [r["minutes"] for r in rows] == [100.0, 90.0, 80.0, 70.0, 60.0]
    first = rows[0]
    assert first["off"] == 115.0 and first["def"] == 110.0 and first["net"] == 0.0
    assert first["team_net"] == 7.5 and first["team_abbr"] == "BOS" and first["team_id"] == BOS_ESPN
    assert len(first["players"]) == 5 and all(p["espn_id"] is None for p in first["players"])
    assert first["players"][0]["name"] == "P. L01"  # unresolved players keep the feed's text


def test_lineups_none_qualifying_and_missing_team_net(pg_session):
    db = pg_session
    assert rx.team_lineups(db, BOS_ESPN, SEASON) == []                 # no rows at all
    add_lineup(db, "A", 19.99)
    assert rx.team_lineups(db, BOS_ESPN, SEASON) == []                 # none reaches 20 minutes
    add_lineup(db, "B", 20.0)
    rows = rx.team_lineups(db, BOS_ESPN, SEASON)
    assert [r["group_id"] for r in rows] == ["B"] and rows[0]["team_net"] is None


def test_team_net_reference_is_nba_stats_only(pg_session):
    db = pg_session
    add_lineup(db, "A", 50.0)
    put_value(db, "team_net_rating", "derived", BOS_ESPN, 9.9, None, entity_type="team")
    assert rx.team_lineups(db, BOS_ESPN, SEASON)[0]["team_net"] is None
    put_value(db, "team_net_rating", "nba_stats", BOS_ESPN, 4.2, None, entity_type="team")
    assert rx.team_lineups(db, BOS_ESPN, SEASON)[0]["team_net"] == 4.2


def test_player_lineups_filter_names_and_no_link(pg_session):
    db = pg_session
    tatum = add_player(db, "4065648", "Jayson Tatum", "SF", team="2")
    add_player(db, "9999", "Not Linked", "PG", team="2")
    assert rx.player_lineups(db, "4065648", SEASON) == []              # no link yet
    link_player(db, TATUM_NBA, "4065648")
    ids_with = [TATUM_NBA, "11", "12", "13", "14"]
    add_lineup(db, "WITH1", 80.0, ids=ids_with, names="J. Tatum - A. One - B. Two - C. Three - D. Four")
    add_lineup(db, "WITH2", 60.0, ids=[TATUM_NBA, "21", "22", "23", "24"])
    add_lineup(db, "WITHOUT", 500.0, ids=["31", "32", "33", "34", "35"])
    put_value(db, "team_net_rating", "nba_stats", BOS_ESPN, 6.0, None, entity_type="team")
    rows = rx.player_lineups(db, "4065648", SEASON)
    assert [r["group_id"] for r in rows] == ["WITH1", "WITH2"]
    names = rows[0]["players"]
    assert names[0] == {"name": "Jayson Tatum", "espn_id": tatum.espn_id}   # linked: app name and id
    assert names[1] == {"name": "A. One", "espn_id": None}                  # unlinked: feed text
    assert rows[0]["team_net"] == 6.0
    assert rx.player_lineups(db, "9999", SEASON) == []                      # linked to nobody


def test_lineup_player_with_a_null_app_name_falls_back_to_feed_text(pg_session):
    """WR-05: a linked player whose players.name is NULL still gives LineupPlayer a text name."""
    from sqlalchemy import update

    from src.api.nba_schemas import LineupPlayer

    db = pg_session
    add_player(db, "4065648", "Jayson Tatum", "SF", team="2")
    link_player(db, TATUM_NBA, "4065648")
    db.execute(update(Player).where(Player.espn_id == "4065648").values(name=None))
    add_lineup(db, "WITH1", 80.0, ids=[TATUM_NBA, "11", "12", "13", "14"],
               names="J. Tatum - A. One - B. Two - C. Three - D. Four")
    db.flush()
    players = rx.player_lineups(db, "4065648", SEASON)[0]["players"]
    assert players[0] == {"name": "J. Tatum", "espn_id": "4065648"}
    assert all(LineupPlayer(**p).name for p in players)


def test_lineups_both_pools_season_types(pg_session):
    db = pg_session
    add_lineup(db, "G", 12.0, season_type=2, net=4.0, poss=100.0)
    add_lineup(db, "G", 10.0, season_type=3, net=10.0, poss=100.0)
    assert rx.team_lineups(db, BOS_ESPN, SEASON, "REG") == []
    assert rx.team_lineups(db, BOS_ESPN, SEASON, "POST") == []
    both = rx.team_lineups(db, BOS_ESPN, SEASON, "BOTH")
    assert len(both) == 1 and both[0]["minutes"] == 22.0 and both[0]["net"] == 7.0
    assert both[0]["team_net"] is None                                       # no stored BOTH period


def test_lineups_reject_bad_input_and_unknown_team(pg_session):
    db = pg_session
    with pytest.raises(ValueError):
        rx.team_lineups(db, BOS_ESPN, SEASON, "SOMETIMES")
    with pytest.raises(ValueError):
        rx.team_lineups(db, BOS_ESPN, 1999)
    with pytest.raises(ValueError):
        rx.team_lineups(db, BOS_ESPN, "DROP")
    assert rx.team_lineups(db, "9999", SEASON) == []                         # not one of the 30
    assert rx.team_lineups(db, None, SEASON) == []


# ------------------------------------------------------------------ shots

def test_shots_cap(pg_session):
    db = pg_session
    add_player(db, "P1", "Shooter", "SG", team="2")
    link_player(db, TATUM_NBA, "P1")
    add_shots(db, TATUM_NBA, "Mid-Range", 1000, 1500)                        # exactly 2,500
    points = rx.player_shot_points(db, "P1", SEASON)
    assert len(points) == 2500
    assert set(points[0]) == {"x", "y", "made"} and points[0]["made"] is True
    assert sum(p["made"] for p in points) == 1000
    add_shots(db, TATUM_NBA, "Mid-Range", 0, 1, start=5000)                  # the 2,501st attempt
    with pytest.raises(rx.TooManyAttempts):
        rx.player_shot_points(db, "P1", SEASON)


def test_shot_points_filter_by_season_type_and_link(pg_session):
    db = pg_session
    add_player(db, "P1", "Shooter", "SG", team="2")
    assert rx.player_shot_points(db, "P1", SEASON) == []                     # no link
    link_player(db, TATUM_NBA, "P1")
    add_shots(db, TATUM_NBA, "Mid-Range", 2, 1)
    add_shots(db, TATUM_NBA, "Mid-Range", 1, 0, season_type=3, start=100)
    add_shots(db, TATUM_NBA, "Mid-Range", 5, 5, season=SEASON - 1, start=200)
    assert len(rx.player_shot_points(db, "P1", SEASON, "REG")) == 3
    assert len(rx.player_shot_points(db, "P1", SEASON, "POST")) == 1
    assert len(rx.player_shot_points(db, "P1", SEASON, "BOTH")) == 4


def test_zone_aggregates_order_and_delta(pg_session):
    db = pg_session
    add_player(db, "P1", "Shooter", "SG", team="2")
    link_player(db, TATUM_NBA, "P1")
    add_shots(db, TATUM_NBA, "Above the Break 3", 40, 60, start=0)           # 40%
    add_shots(db, TATUM_NBA, "Restricted Area", 30, 10, start=1000)          # 75%
    add_shots(db, TATUM_NBA, "Backcourt", 0, 2, start=2000)
    add_shots(db, TATUM_NBA, "Left Corner 3", 1, 0, start=3000)              # tiny sample still shown
    add_league(db, "Above the Break 3", 1000, 350)                           # 35%
    add_league(db, "Restricted Area", 1000, 650)                             # 65%
    add_league(db, "Backcourt", 100, 5)
    zones = rx.player_shot_zones(db, "P1", SEASON)
    assert [z["zone"] for z in zones] == ["Restricted Area", "Left Corner 3", "Above the Break 3", "Backcourt"]
    by = {z["zone"]: z for z in zones}
    assert by["Above the Break 3"]["fgm"] == 40 and by["Above the Break 3"]["fga"] == 100
    assert by["Above the Break 3"]["pct"] == pytest.approx(0.40)
    assert by["Above the Break 3"]["league_pct"] == pytest.approx(0.35)
    assert by["Above the Break 3"]["delta"] == pytest.approx(0.05)           # fraction points
    assert by["Restricted Area"]["delta"] == pytest.approx(0.10)
    assert by["Left Corner 3"]["fga"] == 1 and by["Left Corner 3"]["league_pct"] is None
    assert by["Left Corner 3"]["delta"] is None                              # no league row: no comparison
    assert "Mid-Range" not in by                                             # zero attempts omitted


def test_team_zones_use_team_shots_and_pool_season_types(pg_session):
    db = pg_session
    add_shots(db, "1", "Mid-Range", 5, 5, team=BOS_NBA, start=0)
    add_shots(db, "2", "Mid-Range", 3, 7, team=BOS_NBA, start=100)
    add_shots(db, "3", "Mid-Range", 9, 1, team=MIA_NBA, start=200)           # another team
    add_shots(db, "1", "Mid-Range", 2, 0, team=BOS_NBA, season_type=3, start=300)
    add_league(db, "Mid-Range", 100, 40)
    add_league(db, "Mid-Range", 10, 6, season_type=3)
    reg = rx.team_shot_zones(db, BOS_ESPN, SEASON, "REG")
    assert len(reg) == 1 and reg[0]["fga"] == 20 and reg[0]["fgm"] == 8
    assert reg[0]["league_pct"] == pytest.approx(0.40)
    both = rx.team_shot_zones(db, BOS_ESPN, SEASON, "BOTH")
    assert both[0]["fga"] == 22 and both[0]["fgm"] == 10
    assert both[0]["league_pct"] == pytest.approx(46 / 110)                 # pooled, not averaged
    assert rx.team_shot_zones(db, "9999", SEASON) == []


def test_shot_status(pg_session):
    db = pg_session
    add_player(db, "P1", "Shooter", "SG", team="2")
    assert rx.shot_status(db, "player", "P1", SEASON) == "missing"          # no link
    link_player(db, TATUM_NBA, "P1")
    assert rx.shot_status(db, "player", "P1", SEASON) == "missing"          # no rows
    add_shots(db, TATUM_NBA, "Mid-Range", 1, 1)
    assert rx.shot_status(db, "player", "P1", SEASON) == "usable"
    assert rx.shot_status(db, "player", "P1", SEASON - 1) == "missing"
    assert rx.shot_status(db, "player", "P1", SEASON, "POST") == "missing"
    assert rx.shot_status(db, "team", BOS_ESPN, SEASON) == "usable"
    assert rx.shot_status(db, "team", "9999", SEASON) == "missing"
    with pytest.raises(ValueError):
        rx.shot_status(db, "league", "1", SEASON)


def test_rejected_link_does_not_resolve(pg_session):
    db = pg_session
    add_player(db, "P1", "Shooter", "SG", team="2")
    link_player(db, TATUM_NBA, "P1", status="quarantined")
    add_shots(db, TATUM_NBA, "Mid-Range", 1, 1)
    assert rx.player_shot_zones(db, "P1", SEASON) == []
    assert rx.nba_person_id(db, "P1") is None
    assert isinstance(db.query(Player).count(), int)
