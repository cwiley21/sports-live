"""Sportradar identity linking: crosswalk teams, exact-profile players, scoped quarantine."""
import json
from datetime import date, datetime
from pathlib import Path

import pytest
from sqlalchemy import func, select

from src.ingest.parse_util import fold_name
from src.models import Game, Player, PlayerGameStat, ProviderIdLink, ProviderLinkEvent
from src.providers.sportradar import parse, teams
from src.sportradar import identity
from tests._admin_helpers import make_engine_session

NOW = datetime(2026, 11, 12, 12, 0, 0)
FIX = Path(__file__).parent / "fixtures" / "sportradar"
P1 = "fixture-plyr-0001-0000-000000000001"
P2 = "fixture-plyr-0002-0000-000000000002"
P3 = "fixture-plyr-0003-0000-000000000003"
P4 = "fixture-plyr-0004-0000-000000000004"


def _roster():
    prof = parse.parse_team_profile(json.loads((FIX / "team_profile_1.json").read_text()))
    return {"kind": "roster", **prof}


def _app(espn_id, name, birth, pos="G", team="14", abbr="MIA"):
    return Player(espn_id=espn_id, sport="nba", name=name, search_name=fold_name(name),
                  position_abbr=pos, birth_date=birth, current_team_id=team, current_team_abbr=abbr)


@pytest.fixture
def db():
    engine, factory = make_engine_session()
    s = factory()
    s.add_all([
        _app("A1", "Fixture Player One", date(1999, 2, 28)),
        _app("A2", "Fixture Player Two", date(1997, 7, 4)),
        _app("A3", "Fixture Player Three", date(2000, 1, 1), pos="F"),  # birth date differs
    ])
    s.commit()
    yield s
    s.close()


def _setup(db):
    roster = _roster()
    report = identity.IdentityReport()
    assert identity.link_team(db, roster["team"], report, NOW) == "espn:14"
    return roster, report


def _link(db, key):
    return db.execute(select(ProviderIdLink).where(
        ProviderIdLink.provider == "sportradar", ProviderIdLink.provider_key == key)).scalar_one_or_none()


def test_team_links_and_rerun_unchanged(db):
    roster = _roster()
    report = identity.IdentityReport()
    assert identity.link_team(db, roster["team"], report, NOW) == "espn:14"
    assert report.counts["team"]["linked"] == 1
    assert identity.link_team(db, roster["team"], report, NOW) == "espn:14"
    assert report.counts["team"]["unchanged"] == 1
    assert identity.team_entity_key(db, roster["team"]["uuid"]) == "espn:14"
    assert identity.team_entity_key(db, "nope") is None


def test_team_disagreeing_pair_raises(db):
    bad = {"uuid": "u", "alias": "BOS", "reference": "1610612748"}
    with pytest.raises(teams.UnknownTeamCode):
        identity.link_team(db, bad, identity.IdentityReport(), NOW)
    assert _link(db, "u") is None


def test_roster_outcomes(db):
    roster, report = _setup(db)
    keys = identity.link_roster(db, roster, report, NOW)
    p = report.counts["player"]
    assert keys == {P1: "espn:A1", P2: "espn:A2"}
    assert p["linked"] == 2 and p["quarantined"] == 1 and p["not_in_app"] == 1
    q = _link(db, P3)
    assert q.status == "quarantined" and q.internal_key is None
    assert "espn:A3" in q.candidates_json
    assert _link(db, P4) is None
    assert identity.player_entity_keys(db, [P1, P2, P3, P4]) == keys


def test_missing_birth_date_never_auto_links(db):
    db.add(_app("A4", "Fixture Player Four", None, pos="C"))
    db.commit()
    roster, report = _setup(db)
    keys = identity.link_roster(db, roster, report, NOW)
    assert P4 not in keys
    assert _link(db, P4).status == "quarantined"


def test_unmappable_position_never_auto_links(db):
    roster, report = _setup(db)
    for p in roster["players"]:
        p["position"] = p["primary_position"] = "GF"
    keys = identity.link_roster(db, roster, report, NOW)
    assert keys == {}
    assert _link(db, P1).status == "quarantined"


def test_unlinked_team_blocks_auto_link(db):
    roster = _roster()  # team never linked
    report = identity.IdentityReport()
    assert identity.link_roster(db, roster, report, NOW) == {}
    assert report.counts["player"]["linked"] == 0


def test_not_in_app_drops_undecided_machine_row_only(db):
    roster, report = _setup(db)
    db.add(ProviderIdLink(provider="sportradar", sport="nba", entity_type="player", provider_key=P4,
                          status="quarantined", match_rule="none", locked=False,
                          created_at=NOW, updated_at=NOW))
    db.commit()
    identity.link_roster(db, roster, report, NOW)
    assert _link(db, P4) is None
    # a decided (admin-locked) row for a not-in-app player is kept
    db.add(ProviderIdLink(provider="sportradar", sport="nba", entity_type="player", provider_key=P4,
                          status="rejected", match_rule="manual", locked=True, decided_by=1,
                          created_at=NOW, updated_at=NOW))
    db.commit()
    identity.link_roster(db, roster, report, NOW)
    assert _link(db, P4).status == "rejected"


def test_locked_link_not_overwritten(db):
    roster, report = _setup(db)
    identity.link_roster(db, roster, report, NOW)
    q = _link(db, P3)
    q.status, q.internal_key, q.match_rule, q.locked = "confirmed", "espn:A3", "manual", True
    db.commit()
    identity.link_roster(db, roster, report, NOW)
    again = _link(db, P3)
    assert again.status == "confirmed" and again.internal_key == "espn:A3"
    assert identity.player_entity_keys(db, [P3]) == {P3: "espn:A3"}
    # changed evidence on a locked link is logged as a conflict, never applied
    roster["players"][2]["birth_date"] = "2002-02-02"
    identity.link_roster(db, roster, report, NOW)
    assert _link(db, P3).internal_key == "espn:A3" and _link(db, P3).conflict


def test_quarantine_cap_defers(db, monkeypatch):
    monkeypatch.setattr(identity, "MAX_QUARANTINE_PER_RUN", 1)
    db.add(_app("A5", "Fixture Player Five", date(1990, 1, 1)))
    db.commit()
    roster, report = _setup(db)
    roster["players"].append({
        "uuid": "fixture-plyr-0005", "full_name": "Fixture Player Five", "position": "G",
        "primary_position": "PG", "birth_date": "1991-01-01"})
    identity.link_roster(db, roster, report, NOW)
    p = report.counts["player"]
    assert p["quarantined"] == 1 and p["deferred"] == 1 and p["linked"] == 2
    assert _link(db, "fixture-plyr-0005") is None


def test_rerun_is_a_no_op(db):
    roster, report = _setup(db)
    identity.link_roster(db, roster, report, NOW)
    links = db.scalar(select(func.count()).select_from(ProviderIdLink))
    events = db.scalar(select(func.count()).select_from(ProviderLinkEvent))
    second = identity.IdentityReport()
    identity.link_roster(db, roster, second, NOW)
    assert db.scalar(select(func.count()).select_from(ProviderIdLink)) == links
    assert db.scalar(select(func.count()).select_from(ProviderLinkEvent)) == events
    p = second.counts["player"]
    assert p["conflict"] == 0 and p["unchanged"] == 3 and p["linked"] == 0


def test_map_position_and_report_merge():
    assert identity.map_position("PG", None) == "G" and identity.map_position("PF", None) == "F"
    assert identity.map_position(None, "C") == "C"
    assert identity.map_position("GF", None) is None and identity.map_position(None, None) is None
    a, b = identity.IdentityReport(), identity.IdentityReport()
    b.bump("player", "linked")
    a.merge(b)
    assert a.to_dict()["player"]["linked"] == 1


def _set_pos(db, espn_id, pos):
    db.execute(select(Player).where(Player.espn_id == espn_id)).scalar_one().position_abbr = pos
    db.commit()


def test_positions_compatible_groups():
    ok = identity.positions_compatible
    assert ok("G", "G") and ok("G", "SG") and ok("F", "PF") and ok("C", "C")
    assert ok("G", "F") and ok("F", "SG") and ok("F", "C") and ok("C", "PF")
    assert not ok("G", "C") and not ok("C", "PG")
    assert not ok(None, "G") and not ok("G", None) and not ok("G", "NA")


@pytest.mark.parametrize("app_pos", ["F", "SF", "SG"])
def test_adjacent_or_same_group_position_auto_links(db, app_pos):
    # P1 is a Sportradar G; the app lists the same person (name, birth date, team) differently.
    _set_pos(db, "A1", app_pos)
    roster, report = _setup(db)
    keys = identity.link_roster(db, roster, report, NOW)
    assert keys[P1] == "espn:A1"
    assert _link(db, P1).status == "auto"


def test_guard_center_never_aligns(db):
    _set_pos(db, "A1", "C")
    roster, report = _setup(db)
    keys = identity.link_roster(db, roster, report, NOW)
    assert P1 not in keys
    assert _link(db, P1).status == "quarantined"


def test_two_compatible_candidates_stay_quarantined(db):
    # A same-name, same-birth-date duplicate on the same team makes the match ambiguous.
    _set_pos(db, "A1", "F")
    db.add(_app("A1-dup", "Fixture Player One", date(1999, 2, 28), pos="SF"))
    db.commit()
    roster, report = _setup(db)
    keys = identity.link_roster(db, roster, report, NOW)
    assert P1 not in keys
    assert _link(db, P1).status == "quarantined"


def test_existing_position_quarantine_promotes_on_rerun(db):
    _set_pos(db, "A1", "C")
    roster, report = _setup(db)
    identity.link_roster(db, roster, report, NOW)
    assert _link(db, P1).status == "quarantined"
    _set_pos(db, "A1", "F")  # e.g. corrected app roster; the old rule would still quarantine
    keys = identity.link_roster(db, _roster(), identity.IdentityReport(), NOW)
    assert keys[P1] == "espn:A1" and _link(db, P1).status == "auto"


def _set_team(db, espn_id, team_id, abbr):
    p = db.execute(select(Player).where(Player.espn_id == espn_id)).scalar_one()
    p.current_team_id, p.current_team_abbr = team_id, abbr
    db.commit()


def test_relink_after_app_roster_catches_up(db):
    # The app still has A1 on another team when the Sportradar roster arrives (stale ESPN roster).
    _set_team(db, "A1", "99", "OLD")
    roster, report = _setup(db)
    identity.link_roster(db, roster, report, NOW)
    assert _link(db, P1).status == "quarantined"
    # The ESPN roster sweep later moves A1 to the team Sportradar reported; no Sportradar call.
    _set_team(db, "A1", "14", "MIA")
    counts = identity.relink_quarantined(db, now=NOW)
    db.commit()
    assert counts["linked"] >= 1
    assert _link(db, P1).status == "auto" and _link(db, P1).internal_key == "espn:A1"


def test_relink_leaves_locked_and_decided_links_alone(db):
    _set_team(db, "A1", "99", "OLD")
    roster, report = _setup(db)
    identity.link_roster(db, roster, report, NOW)
    q = _link(db, P1)
    q.locked = True
    db.commit()
    _set_team(db, "A1", "14", "MIA")
    before = {k: (_link(db, k).status, _link(db, k).internal_key) for k in (P1, P2)}
    identity.relink_quarantined(db, now=NOW)
    assert _link(db, P1).status == "quarantined" and _link(db, P1).internal_key is None  # locked
    assert (_link(db, P2).status, _link(db, P2).internal_key) == before[P2]  # decided: unchanged


def test_traded_player_matches_current_roster_not_last_stat_line(db):
    # A1's last game was for another team; the app roster (and Sportradar) now list him on MIA.
    a1 = db.execute(select(Player).where(Player.espn_id == "A1")).scalar_one()
    g = Game(espn_id="OLD1", sport="nba", game_date=datetime(2026, 11, 10),
             home_team_abbr="OLD", away_team_abbr="XXX", home_team_id="99", away_team_id="98")
    db.add(g)
    db.flush()
    db.add(PlayerGameStat(player_id=a1.id, game_id=g.id, sport="nba", team_abbr="OLD", team_id="99"))
    db.commit()
    roster, report = _setup(db)
    keys = identity.link_roster(db, roster, report, NOW)
    assert keys[P1] == "espn:A1" and _link(db, P1).status == "auto"


def test_aligned_link_keeps_sportradar_position_in_snapshot(db):
    """WR-05: the snapshot keeps what Sportradar reported; matching used the app's position."""
    _set_pos(db, "A1", "F")  # Sportradar lists P1 as G
    roster, report = _setup(db)
    identity.link_roster(db, roster, report, NOW)
    snap = json.loads(_link(db, P1).provider_snapshot_json)
    assert _link(db, P1).status == "auto"
    assert snap["position"] == "F" and snap["provider_position"] == "G"
    # Unaligned links carry no extra key, so their stored snapshots are unchanged.
    assert "provider_position" not in json.loads(_link(db, P2).provider_snapshot_json)


def test_locked_aligned_link_rerun_is_not_a_conflict(db):
    """provider_position is context, not identity: a re-run must not flag a decided link."""
    _set_pos(db, "A1", "F")
    roster, report = _setup(db)
    identity.link_roster(db, roster, report, NOW)
    link = _link(db, P1)
    # Simulate a link stored before this fix (no provider_position) that an admin then locked.
    snap = json.loads(link.provider_snapshot_json)
    snap.pop("provider_position")
    link.provider_snapshot_json = json.dumps(snap)
    link.locked, link.status, link.decided_by = True, "confirmed", 1
    db.commit()
    rerun = identity.IdentityReport()
    identity.link_roster(db, _roster(), rerun, NOW)
    assert _link(db, P1).conflict is None
    assert rerun.to_dict()["player"].get("conflict", 0) == 0


def test_relink_starts_from_sportradar_position(db):
    _set_pos(db, "A1", "F")
    _set_team(db, "A1", "99", "OLD")
    roster, report = _setup(db)
    identity.link_roster(db, roster, report, NOW)
    assert _link(db, P1).status == "quarantined"
    _set_team(db, "A1", "14", "MIA")
    identity.relink_quarantined(db, now=NOW)
    snap = json.loads(_link(db, P1).provider_snapshot_json)
    assert _link(db, P1).status == "auto"
    assert snap["position"] == "F" and snap["provider_position"] == "G"


def test_app_has_player_needs_name_not_just_birth_date(db):
    """WR-06: a shared birth date with an unrelated app player is not a plausible match."""
    has = identity._app_has_player
    assert has(db, fold_name("Fixture Player One"), date(1999, 2, 28))
    assert has(db, fold_name("Fixture Player One"), None)  # name alone still counts
    assert not has(db, fold_name("Somebody Else"), date(1999, 2, 28))  # birth date alone does not
    # A first-name variant with the same last name and birth date still reaches the linker.
    db.add(_app("A9", "Nicolas Claxton", date(1995, 4, 17)))
    db.commit()
    assert has(db, fold_name("Nic Claxton"), date(1995, 4, 17))
    assert not has(db, fold_name("Nic Claxton"), date(1995, 4, 18))
    assert not has(db, fold_name("Nic Laxton"), date(1995, 4, 17))  # suffix of a word, not a last name
    assert not has(db, "", None)


def test_unrelated_player_sharing_a_birth_date_is_not_in_app(db):
    roster, report = _setup(db)
    roster["players"].append({"uuid": "fixture-plyr-0099", "full_name": "Unrelated Rookie",
                              "position": "G", "primary_position": "PG", "birth_date": "1999-02-28"})
    identity.link_roster(db, roster, report, NOW)
    assert _link(db, "fixture-plyr-0099") is None
    assert report.counts["player"]["not_in_app"] == 2
