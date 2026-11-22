"""nflverse identity reconciliation: exact ESPN crosswalk, history scoping, idempotence."""
from tests._pgdb import pg_engine

import json
from datetime import datetime

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from src.models import (
    Game, NflverseAsset, NflverseGame, NflversePlayer, Player, ProviderIdLink, ProviderLinkEvent,
)
from src.nflverse import identity
from src.nflverse.teams import UnknownTeamCode, resolve_team

NOW = datetime(2026, 11, 10, 12, 0, 0)


def _app_game(espn_id, season, home="LAR", away="SEA", hid="14", aid="26"):
    return Game(espn_id=espn_id, sport="nfl", season=season, game_date=datetime(season, 9, 10),
                home_team_id=hid, home_team_abbr=home, away_team_id=aid, away_team_abbr=away,
                state="post", completed=True)


@pytest.fixture
def db():
    engine = pg_engine()

    s = sessionmaker(bind=engine, expire_on_commit=False)()
    s.add_all([
        _app_game("G1", 2022),
        _app_game("G3", 2022, home="WSH", away="LAR", hid="28", aid="14"),
        Player(espn_id="E1", sport="nfl", name="Ann One", search_name="ann one", position_abbr="QB"),
        Player(espn_id="E9", sport="nfl", name="Old Timer", search_name="old timer", position_abbr="QB"),
        NflversePlayer(gsis_id="00-1", name="Ann One", position="QB", latest_team="LA", espn_id="E1",
                       last_season=2025),
        NflversePlayer(gsis_id="00-2", name="Bob Two", position="WR", latest_team="SEA", espn_id="NOPE",
                       last_season=2025),
        NflversePlayer(gsis_id="00-3", name="Old Retiree", position="QB", latest_team="DAL", espn_id=None,
                       last_season=2015),
        NflverseGame(game_id="2022_01_SEA_LA", season=2022, season_type="REG", week=1,
                     gameday=datetime(2022, 9, 10), home_team="LA", away_team="SEA", espn="G1"),
        NflverseGame(game_id="2010_01_X", season=2010, season_type="REG", week=1,
                     gameday=datetime(2010, 9, 10), home_team="DAL", away_team="CHI", espn="OLD"),
    ])
    s.commit()
    yield s
    s.close()


def _links(db, entity):
    return list(db.execute(select(ProviderIdLink).where(ProviderIdLink.entity_type == entity,
                                                        ProviderIdLink.provider == "nflverse")).scalars())


def test_player_scoping_and_outcomes(db):
    report = identity.link_reference(db, NOW)
    p = report.counts["player"]
    assert p["linked"] == 1 and p["not_in_app"] == 1 and p["outside_app_history"] == 1
    assert p["quarantined"] == 0
    by_key = {l.provider_key: l for l in _links(db, "player")}
    assert by_key["00-1"].status == "auto" and by_key["00-1"].internal_key == "espn:E1"
    # an ESPN id the app does not have is not a review item: no link row at all
    assert "00-2" not in by_key
    assert "00-3" not in by_key


def test_not_in_app_player_links_once_the_app_has_it(db):
    identity.link_reference(db, NOW)
    db.add(Player(espn_id="NOPE", sport="nfl", name="Bob Two", search_name="bob two",
                  position_abbr="WR"))
    db.flush()
    report = identity.link_reference(db, NOW)
    by_key = {l.provider_key: l for l in _links(db, "player")}
    assert by_key["00-2"].status == "auto" and by_key["00-2"].internal_key == "espn:NOPE"
    assert report.counts["player"]["not_in_app"] == 0


def test_old_undecided_quarantine_is_removed_but_decided_rows_stay(db):
    from src.models import ProviderLinkEvent
    stale = ProviderIdLink(provider="nflverse", sport="nfl", entity_type="player", provider_key="00-2",
                           status="quarantined", match_rule="none", locked=False)
    db.add(stale)
    db.flush()
    db.add(ProviderLinkEvent(link_id=stale.id, event="quarantined",
                             detail_json='{"reason": "crosswalk_unknown"}', created_at=NOW))
    db.flush()
    identity.link_reference(db, NOW)
    assert "00-2" not in {l.provider_key for l in _links(db, "player")}
    assert db.scalar(select(func.count()).select_from(ProviderLinkEvent)
                     .where(ProviderLinkEvent.link_id == stale.id)) == 0


def test_admin_decided_row_for_missing_player_is_kept(db):
    kept = ProviderIdLink(provider="nflverse", sport="nfl", entity_type="player", provider_key="00-2",
                          status="rejected", match_rule="manual", locked=True, decided_by=1)
    db.add(kept)
    db.flush()
    identity.link_reference(db, NOW)
    by_key = {l.provider_key: l for l in _links(db, "player")}
    assert by_key["00-2"].status == "rejected"


def test_player_without_espn_id_still_goes_to_review(db):
    db.add_all([
        NflversePlayer(gsis_id="00-4", name="No Id", position="TE", latest_team="SEA", espn_id=None,
                       last_season=2025),
        # a different player at the same team and position: not a candidate
        Player(espn_id="E5", sport="nfl", name="Teammate Tight End", search_name="teammate tight end",
               position_abbr="TE", current_team_abbr="SEA", current_team_id="26"),
    ])
    db.flush()
    report = identity.link_reference(db, NOW)
    by_key = {l.provider_key: l for l in _links(db, "player")}
    assert by_key["00-4"].status == "quarantined"
    assert report.counts["player"]["quarantined"] == 1
    assert json.loads(by_key["00-4"].candidates_json or "[]") == []


def test_app_first_season_moves(db):
    assert identity.app_first_season(db) == 2022
    db.query(Game).delete()
    db.add(_app_game("G2", 2024))
    db.commit()
    assert identity.app_first_season(db) == 2024
    report = identity.link_reference(db, NOW)
    assert report.counts["game"]["outside_app_history"] == 2


def test_teams_link_and_aliases(db):
    identity.link_reference(db, NOW)
    teams = {l.provider_key: l for l in _links(db, "team")}
    assert teams["LAR"].internal_key == "espn:14" and teams["WSH"].internal_key == "espn:28"
    assert resolve_team("LA") == resolve_team("LAR") == "14"
    assert resolve_team("WAS") == resolve_team("WSH") == "28"
    with pytest.raises(UnknownTeamCode):
        resolve_team("ZZZ")


def test_games_scoped(db):
    report = identity.link_reference(db, NOW)
    g = report.counts["game"]
    assert g["linked"] == 1 and g["outside_app_history"] == 1
    assert identity.nfl_game_for_espn(db, "G1") == "2022_01_SEA_LA"


def test_second_run_is_unchanged(db):
    identity.link_reference(db, NOW)
    before = db.scalar(select(func.count()).select_from(ProviderLinkEvent))
    n_links = db.scalar(select(func.count()).select_from(ProviderIdLink))
    report = identity.link_reference(db, NOW)
    assert db.scalar(select(func.count()).select_from(ProviderLinkEvent)) == before
    assert db.scalar(select(func.count()).select_from(ProviderIdLink)) == n_links
    for entity in ("player", "team", "game"):
        c = report.counts[entity]
        assert c["linked"] == 0 and c["conflict"] == 0 and c["unchanged"] > 0


def test_report_shape(db):
    report = identity.link_reference(db, NOW).to_dict()
    for entity in ("player", "team", "game"):
        assert set(report[entity]) >= {"linked", "quarantined", "outside_app_history", "unchanged"}


def test_gsis_resolver_follows_repoint(db):
    assert identity.gsis_for_espn_player(db, "E1") is None
    identity.link_reference(db, NOW)
    assert identity.gsis_for_espn_player(db, "E1") == "00-1"
    assert identity.espn_player_for_gsis(db, "00-1") == "E1"
    assert identity.gsis_for_espn_player(db, "NOPE") is None
    link = next(l for l in _links(db, "player") if l.provider_key == "00-1")
    link.internal_key = "espn:E9"
    db.flush()
    assert identity.gsis_for_espn_player(db, "E1") is None
    assert identity.gsis_for_espn_player(db, "E9") == "00-1"


def test_persist_and_load_report(db):
    assert identity.load_report(db) is None
    report = identity.link_reference(db, NOW)
    identity.persist_report(db, report)
    db.commit()
    assert identity.load_report(db) == report.to_dict()
    asset = db.get(NflverseAsset, ("ref", "all"))
    asset.report_json = '{"inserted": 5, "identity": {}}'
    identity.persist_report(db, report)
    assert '"inserted": 5' in db.get(NflverseAsset, ("ref", "all")).report_json


def test_team_and_game_resolvers(db):
    identity.link_reference(db, NOW)
    assert identity.nfl_team_for_espn(db, "14") == "LAR"
    assert identity.nfl_team_for_espn(db, "28") == "WSH"
    assert identity.nfl_team_for_espn(db, "999") is None
