"""Phase 31 plan 01: uq_provider_game_team_target index shape, scope and race behaviour."""
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from scripts.id_map_dup_probe import find_duplicate_decided_links
from src.linking.records import ProviderRecord
from src.linking.service import link_record
from src.models import Game, ProviderIdLink

IDX = "uq_provider_game_team_target"


def _link(provider, key, internal, status="auto", entity="game"):
    return ProviderIdLink(provider=provider, sport="nfl", entity_type=entity, provider_key=key,
                          internal_key=internal, status=status, match_rule="crosswalk_id")


def test_index_shape(lab_db):
    d = lab_db.execute(text("select indexdef from pg_indexes where indexname = :n"), {"n": IDX}).scalar_one()
    assert "UNIQUE" in d and "WHERE" in d and "'game'" in d and "'team'" in d


def test_same_provider_duplicate_rejected(lab_db):
    lab_db.add(_link("fake_fallback", "g1", "espn:100"))
    lab_db.add(_link("fake_fallback", "g2", "espn:100"))
    with pytest.raises(IntegrityError):
        lab_db.flush()


def test_per_provider_scope(lab_db):
    lab_db.add(_link("nflverse", "g1", "espn:100"))
    lab_db.add(_link("fake_fallback", "g2", "espn:100"))
    lab_db.flush()


def test_quarantined_does_not_conflict(lab_db):
    lab_db.add(_link("fake_fallback", "g1", "espn:100"))
    lab_db.add(_link("fake_fallback", "g2", "espn:100", status="quarantined"))
    lab_db.flush()


def _rec(entity, key, espn):
    return ProviderRecord(provider="fake_fallback", sport="nfl", entity_type=entity,
                          provider_key=key, crosswalk={"espn": espn})


def test_game_race_one_winner(lab_db):
    lab_db.add(Game(espn_id="401", sport="nfl", home_team_id="1", home_team_abbr="ATL",
                    away_team_id="2", away_team_abbr="BAL"))
    lab_db.flush()
    first = link_record(lab_db, _rec("game", "fb-a", "401"))
    second = link_record(lab_db, _rec("game", "fb-b", "401"))
    assert first.link.status == "auto"
    assert second.link.status == "quarantined"
    rows = lab_db.scalars(select(ProviderIdLink).where(ProviderIdLink.provider == "fake_fallback")).all()
    assert sorted(r.status for r in rows) == ["auto", "quarantined"]


def test_team_race_one_winner(lab_db):
    lab_db.add(Game(espn_id="402", sport="nfl", home_team_id="1", home_team_abbr="ATL",
                    away_team_id="2", away_team_abbr="BAL"))
    lab_db.flush()
    first = link_record(lab_db, _rec("team", "fb-t1", "1"))
    second = link_record(lab_db, _rec("team", "fb-t2", "1"))
    assert first.link.status == "auto"
    assert second.link.status == "quarantined"


def test_probe_clean(lab_db):
    lab_db.add(_link("fake_fallback", "g1", "espn:100"))
    lab_db.flush()
    assert find_duplicate_decided_links(lab_db) == []


def test_probe_reports_planted_duplicate(lab_db):
    lab_db.execute(text(f"DROP INDEX {IDX}"))
    lab_db.add(_link("fake_fallback", "g1", "espn:100"))
    lab_db.add(_link("fake_fallback", "g2", "espn:100"))
    lab_db.flush()
    assert find_duplicate_decided_links(lab_db) == [("fake_fallback", "nfl", "game", "espn:100", 2)]
    lab_db.rollback()
    assert lab_db.execute(text("select count(*) from pg_indexes where indexname = :n"),
                          {"n": IDX}).scalar_one() == 1
