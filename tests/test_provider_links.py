"""Linking service: auto/quarantine, D-03 conflicts, manual decisions and Create-new (11-12)."""
import dataclasses
import json
from datetime import datetime

import pytest
from sqlalchemy import func, select

from src.linking import service
from src.linking.matcher import MATCHERS
from src.linking.records import MatchOutcome
from src.linking.service import link_record
from src.models import (
    CanonicalEntity, Game, Player, PlayerGameStat, ProviderIdLink, ProviderLinkEvent, TeamGameStat,
)
from tests.test_link_matchers import B, case, db, rec  # noqa: F401  (db fixture)

NOW = datetime(2026, 1, 1, 12, 0, 0)


def events(db, link=None):
    q = select(ProviderLinkEvent).order_by(ProviderLinkEvent.id)
    if link is not None:
        q = q.where(ProviderLinkEvent.link_id == link.id)
    return list(db.execute(q).scalars())


def count(db, model):
    return db.scalar(select(func.count()).select_from(model))


def player_rec(c, sport="nfl", **over):
    return dataclasses.replace(rec(case("players", c), sport), **over)


def lock(db, link, status="confirmed", internal_key="espn:P1"):
    link.status, link.internal_key, link.match_rule, link.locked = status, internal_key, "manual", True
    link.decided_by, link.decided_at = 7, NOW
    db.flush()


# ----------------------------------------------------------------------------- auto / quarantine

def test_crosswalk_id_autolinks(db):
    res = link_record(db, player_rec("a"), now=NOW)
    assert res.outcome == "auto" and res.created is True
    link = res.link
    assert (link.status, link.match_rule, link.internal_key, link.locked) == ("auto", "crosswalk_id", "espn:P1", False)
    assert [e.event for e in events(db, link)] == ["auto_linked"]
    snap = json.loads(link.provider_snapshot_json)
    assert snap["name"] == "Alex Fixture" and snap["crosswalk"] == {"espn": "P1"}
    b = link_record(db, player_rec("b", "nba"), now=NOW)
    assert b.link.match_rule == "exact_profile" and b.link.internal_key == "espn:N1"


def test_ambiguous_and_unmatched_quarantine(db):
    for c, reason in (("c", "ambiguous_exact_profile"), ("d", "no_match"), ("i", "insufficient_profile")):
        res = link_record(db, player_rec(c), now=NOW)
        assert res.outcome == "quarantined" and res.created
        assert res.link.status == "quarantined" and res.link.internal_key is None
        assert len(json.loads(res.link.candidates_json)) <= 3
        ev = events(db, res.link)
        assert [e.event for e in ev] == ["quarantined"] and json.loads(ev[0].detail_json)["reason"] == reason
    ambiguous = db.scalar(select(ProviderIdLink).where(ProviderIdLink.provider_key == "B-300"))
    assert len(json.loads(ambiguous.candidates_json)) == 2


def test_import_twice_is_idempotent(db):
    for c in ("a", "c", "d"):
        link_record(db, player_rec(c), now=NOW)
    before = ([(l.provider_key, l.status, l.internal_key, l.candidates_json, l.provider_snapshot_json)
               for l in db.scalars(select(ProviderIdLink).order_by(ProviderIdLink.id))], len(events(db)))
    for c in ("a", "c", "d"):
        res = link_record(db, player_rec(c), now=NOW)
        assert res.outcome == "unchanged" and not res.created
    after = ([(l.provider_key, l.status, l.internal_key, l.candidates_json, l.provider_snapshot_json)
              for l in db.scalars(select(ProviderIdLink).order_by(ProviderIdLink.id))], len(events(db)))
    assert before == after


def test_two_keys_one_player_second_quarantined(db):
    first = link_record(db, player_rec("a"), now=NOW)
    second = link_record(db, player_rec("j"), now=NOW)
    assert first.link.status == "auto"
    assert second.outcome == "quarantined" and second.link.status == "quarantined"
    assert json.loads(events(db, second.link)[0].detail_json)["reason"] == "internal_already_linked"


def test_quarantined_becomes_auto_with_new_evidence(db):
    first = link_record(db, player_rec("a", crosswalk={"espn": "NOPE"}), now=NOW)
    assert first.outcome == "quarantined"
    res = link_record(db, player_rec("a"), now=NOW)
    assert res.outcome == "auto" and not res.created
    assert res.link.id == first.link.id and res.link.internal_key == "espn:P1"
    assert res.link.candidates_json is None
    assert [e.event for e in events(db, res.link)] == ["quarantined", "auto_linked"]


def test_auto_link_invalidated_not_repointed(db):
    link = link_record(db, player_rec("a"), now=NOW).link
    res = link_record(db, player_rec("a", crosswalk={"espn": "P2"}), now=NOW)  # now points elsewhere
    assert res.outcome == "invalidated" and res.link.id == link.id
    assert (link.status, link.internal_key, link.locked) == ("quarantined", None, False)
    assert [e.event for e in events(db, link)] == ["auto_linked", "auto_link_invalidated"]
    quarantined = link_record(db, player_rec("b", "nba"), now=NOW).link
    res2 = link_record(db, player_rec("b", "nba", position="C"), now=NOW)
    assert res2.outcome == "invalidated" and quarantined.status == "quarantined"


# ----------------------------------------------------------------------------- locked / conflict

def locked_link(db, status="confirmed", internal_key="espn:P1"):
    link = link_record(db, player_rec("e"), now=NOW).link  # quarantined (no match)
    lock(db, link, status, internal_key if status != "rejected" else None)
    return link


def test_manual_decision_wins(db, monkeypatch):
    link = locked_link(db)
    before = (link.status, link.internal_key, link.locked, link.decided_by, link.candidates_json)
    monkeypatch.setitem(MATCHERS, "player", lambda d, r: MatchOutcome(kind="auto", internal_key="espn:N1",
                                                                      rule="exact_profile"))
    res = link_record(db, player_rec("e"), now=NOW)  # identical evidence
    assert res.outcome == "unchanged" and link.conflict is None
    assert before == (link.status, link.internal_key, link.locked, link.decided_by, link.candidates_json)
    assert [e.event for e in events(db, link)] == ["quarantined"]


def test_conflict_not_applied_and_logged(db, monkeypatch):
    link = locked_link(db)
    monkeypatch.setitem(MATCHERS, "player", lambda d, r: MatchOutcome(kind="auto", internal_key="espn:N1",
                                                                      rule="exact_profile"))
    res = link_record(db, player_rec("e", position="TE", crosswalk={"espn": "P9"}), now=NOW)
    assert res.outcome == "conflict" and res.conflict_logged
    assert (link.status, link.internal_key, link.locked, link.decided_by) == ("confirmed", "espn:P1", True, 7)
    conflict = json.loads(link.conflict)
    assert conflict["manual_internal_key"] == "espn:P1" and conflict["incoming_internal_key"] == "espn:N1"
    assert conflict["incoming_rule"] == "exact_profile" and conflict["manual_status"] == "confirmed"
    assert conflict["changed_fields"] == ["crosswalk", "position"] and conflict["fingerprint"]
    assert link.conflict_reviewed_at is None
    ev = events(db, link)[-1]
    assert ev.event == "conflict_logged" and json.loads(ev.detail_json)["incoming_snapshot"]["position"] == "TE"


def test_conflict_logged_even_when_matcher_cannot_resolve(db):
    link = locked_link(db, "rejected")
    res = link_record(db, player_rec("e", name="Someone Else"), now=NOW)
    assert res.outcome == "conflict" and json.loads(link.conflict)["incoming_internal_key"] is None
    assert link.status == "rejected" and link.internal_key is None


def test_repeated_conflict_not_duplicated(db):
    link = locked_link(db)
    changed = player_rec("e", position="TE")
    link_record(db, changed, now=NOW)
    link.conflict_reviewed_at = NOW
    db.flush()
    n = len(events(db, link))
    res = link_record(db, changed, now=NOW)
    assert res.outcome == "conflict" and not res.conflict_logged
    assert len(events(db, link)) == n and link.conflict_reviewed_at == NOW


@pytest.mark.parametrize("status", ["confirmed", "rejected"])
def test_new_as_of_date_alone_is_not_a_conflict(db, status):
    """MD-04: daily imports that only move as_of_date leave decided links alone."""
    from datetime import date
    link = locked_link(db, status)
    link_record(db, player_rec("e", position="TE"), now=NOW)  # a real conflict, then reviewed
    link.conflict_reviewed_at, link.conflict_reviewed_by = NOW, 3
    db.flush()
    n = len(events(db, link))
    for day in (date(2026, 1, 2), date(2026, 1, 3)):
        res = link_record(db, player_rec("e", position="TE", as_of_date=day), now=NOW)
        assert res.outcome == "conflict" and not res.conflict_logged
        assert link.conflict_reviewed_at == NOW and link.conflict_reviewed_by == 3
    assert len(events(db, link)) == n
    res = link_record(db, player_rec("e", as_of_date=date(2026, 1, 4)), now=NOW)
    assert res.outcome == "unchanged"  # same identity as the stored snapshot


def test_changed_conflict_resets_review(db):
    link = locked_link(db)
    link_record(db, player_rec("e", position="TE"), now=NOW)
    link.conflict_reviewed_at, link.conflict_reviewed_by = NOW, 3
    db.flush()
    n = len(events(db, link))
    res = link_record(db, player_rec("e", position="K"), now=NOW)
    assert res.conflict_logged and link.conflict_reviewed_at is None and link.conflict_reviewed_by is None
    assert len(events(db, link)) == n + 1


# ----------------------------------------------------------------------------- invariants

def test_no_game_or_player_rows_created(db):
    tables = (Game, Player, PlayerGameStat, TeamGameStat)
    before = [count(db, t) for t in tables]
    for c in ("a", "c", "d", "e", "i", "j"):
        link_record(db, player_rec(c), now=NOW)
    for r in B["teams"]:
        link_record(db, rec(r, "nfl", "team"), now=NOW)
    for r in B["games"]:
        link_record(db, rec(r, "nfl", "game"), now=NOW)
    assert [count(db, t) for t in tables] == before
    assert count(db, ProviderIdLink) == 6 + 2 + 2


def test_service_never_commits(db, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("commit called")
    monkeypatch.setattr(db, "commit", boom)
    link_record(db, player_rec("a"), now=NOW)
    link_record(db, player_rec("d"), now=NOW)
    with open(service.__file__, encoding="utf-8") as fh:
        assert "commit()" not in fh.read()


def test_integrity_race_on_target_recovers_via_savepoint(db, monkeypatch):
    first = link_record(db, player_rec("a"), now=NOW).link
    db.add(CanonicalEntity(entity_type="player", sport="nfl", display_name="outer unit write"))
    db.flush()
    # matcher (stale read) claims the same player is free for a different provider key
    monkeypatch.setitem(MATCHERS, "player", lambda d, r: MatchOutcome(kind="auto", internal_key="espn:P1",
                                                                      rule="crosswalk_id"))
    res = link_record(db, player_rec("j"), now=NOW)
    assert res.outcome == "quarantined" and res.created and res.link.internal_key is None
    assert first.status == "auto" and first.internal_key == "espn:P1"
    assert json.loads(events(db, res.link)[0].detail_json)["reason"] == "internal_already_linked"
    assert count(db, CanonicalEntity) == 1  # earlier outer write survived the failed flush
    assert db.scalar(select(func.count()).select_from(ProviderIdLink).where(
        ProviderIdLink.internal_key == "espn:P1")) == 1


# ----------------------------------------------------------------------------- manual decisions

def quarantined(db, c="c"):
    res = link_record(db, player_rec(c), now=NOW)
    assert res.link.status == "quarantined"
    return res.link


def test_confirm_requires_listed_candidate(db):
    from src.linking.keys import resolve_internal
    link = quarantined(db)
    with pytest.raises(service.NotACandidate):
        service.confirm_link(db, link.id, "espn:N1", actor_user_id=5, now=NOW)
    assert link.status == "quarantined"
    done = service.confirm_link(db, link.id, "espn:P2", actor_user_id=5, now=NOW)
    assert (done.status, done.internal_key, done.match_rule, done.locked) == ("confirmed", "espn:P2", "manual", True)
    assert done.decided_by == 5 and done.decided_at == NOW
    ev = events(db, done)[-1]
    assert ev.event == "confirmed" and ev.actor_user_id == 5
    assert resolve_internal(db, "fixture_b", "nfl", "player", "B-300").key == "espn:P2"
    with pytest.raises(service.LinkNotFound):
        service.confirm_link(db, 9999, "espn:P2", actor_user_id=5)


def test_reject_locks_record(db):
    from src.linking.keys import resolve_internal
    link = quarantined(db)
    done = service.reject_link(db, link.id, actor_user_id=5, now=NOW)
    assert (done.status, done.internal_key, done.locked, done.match_rule) == ("rejected", None, True, "manual")
    assert events(db, done)[-1].event == "rejected"
    assert resolve_internal(db, "fixture_b", "nfl", "player", "B-300") is None


def test_create_new_player_and_team_only(db):
    link = quarantined(db, "d")
    players, canon = count(db, Player), count(db, CanonicalEntity)
    done = service.create_new_link(db, link.id, actor_user_id=5, now=NOW)
    assert done.status == "created" and done.locked and done.match_rule == "manual"
    entity = db.scalar(select(CanonicalEntity))
    assert done.internal_key == f"canon:{entity.id}" and entity.created_by_link_id == link.id
    assert entity.display_name == "Nobody Fixture" and entity.entity_type == "player"
    assert count(db, CanonicalEntity) == canon + 1 and count(db, Player) == players
    team = link_record(db, rec(case("teams", "k", 1), "nfl", "team"), now=NOW).link
    assert team.status == "quarantined"
    assert service.create_new_link(db, team.id, actor_user_id=5, now=NOW).internal_key.startswith("canon:")


def test_create_new_game_refused(db):
    game = link_record(db, rec(case("games", "h"), "nfl", "game"), now=NOW).link
    assert game.status == "quarantined"
    n = count(db, CanonicalEntity)
    with pytest.raises(service.CreateNotAllowed):
        service.create_new_link(db, game.id, actor_user_id=5, now=NOW)
    assert count(db, CanonicalEntity) == n and game.status == "quarantined"


def test_players_table_untouched_by_create_new(db):
    link = quarantined(db, "d")
    before = [(p.espn_id, p.name) for p in db.scalars(select(Player).order_by(Player.id))]
    service.create_new_link(db, link.id, actor_user_id=5, now=NOW)
    assert before == [(p.espn_id, p.name) for p in db.scalars(select(Player).order_by(Player.id))]
    assert count(db, Game) == 2


def test_double_decision_409(db):
    link = quarantined(db)
    service.confirm_link(db, link.id, "espn:P2", actor_user_id=5, now=NOW)
    for call in (lambda: service.confirm_link(db, link.id, "espn:P3", actor_user_id=6),
                 lambda: service.reject_link(db, link.id, actor_user_id=6),
                 lambda: service.create_new_link(db, link.id, actor_user_id=6)):
        with pytest.raises(service.AlreadyDecided):
            call()
    assert link.internal_key == "espn:P2" and link.decided_by == 5


def test_stale_claim_loses(db):
    link = quarantined(db)
    assert service._claim(db, link.id, service._decision_values("rejected", None, 1, NOW)) is True
    assert service._claim(db, link.id, service._decision_values("confirmed", "espn:P2", 2, NOW)) is False


def test_concurrent_decisions_one_winner(tmp_path):
    import threading
    from tests._pgdb import file_engine, session_factory
    factory = session_factory(file_engine(tmp_path))
    seed = factory()
    link = link_record(seed, player_rec("c"), now=NOW).link  # empty players table -> quarantined
    link.candidates_json = json.dumps([{"internal_key": "espn:P2"}])
    link_id = link.id
    seed.commit()
    seed.close()
    results = []
    barrier = threading.Barrier(2)

    def worker(kind):
        s = factory()
        try:
            barrier.wait()
            if kind == "confirm":
                service.confirm_link(s, link_id, "espn:P2", actor_user_id=1)
            else:
                service.reject_link(s, link_id, actor_user_id=2)
            s.commit()
            results.append("ok")
        except service.AlreadyDecided:
            s.rollback()
            results.append("409")
        finally:
            s.close()

    threads = [threading.Thread(target=worker, args=(k,)) for k in ("confirm", "reject")]
    [t.start() for t in threads]
    [t.join(60) for t in threads]
    assert sorted(results) == ["409", "ok"]
    check = factory()
    assert check.scalar(select(func.count()).select_from(ProviderLinkEvent).where(
        ProviderLinkEvent.event.in_(("confirmed", "rejected")))) == 1
    check.close()


def test_review_conflict_clears_flag_only(db):
    link = locked_link(db)
    link_record(db, player_rec("e", position="TE"), now=NOW)
    before = (link.status, link.internal_key, link.locked, link.decided_by, link.candidates_json, link.conflict)
    done = service.review_conflict(db, link.id, actor_user_id=9, now=NOW)
    assert done.conflict_reviewed_at == NOW and done.conflict_reviewed_by == 9
    assert before == (done.status, done.internal_key, done.locked, done.decided_by, done.candidates_json, done.conflict)
    assert events(db, done)[-1].event == "conflict_reviewed"
    with pytest.raises(service.AlreadyDecided):
        service.review_conflict(db, link.id, actor_user_id=9)
    plain = quarantined(db, "d")
    with pytest.raises(service.AlreadyDecided):
        service.review_conflict(db, plain.id, actor_user_id=9)


def test_reimport_after_create_new_resolves_canon(db):
    from src.linking.keys import resolve_internal
    link = quarantined(db, "d")
    done = service.create_new_link(db, link.id, actor_user_id=5, now=NOW)
    n = len(events(db))
    snap = done.provider_snapshot_json
    res = link_record(db, player_rec("d"), now=NOW)
    assert res.outcome == "unchanged" and len(events(db)) == n and done.provider_snapshot_json == snap
    assert resolve_internal(db, "fixture_b", "nfl", "player", "B-400").key == done.internal_key
    changed = player_rec("d", crosswalk={"espn": "P1"})
    assert link_record(db, changed, now=NOW).conflict_logged is True
    assert link_record(db, changed, now=NOW).conflict_logged is False
    assert done.status == "created" and done.internal_key.startswith("canon:")


def test_confirm_target_occupied_keeps_quarantine(db):
    winner = link_record(db, player_rec("a"), now=NOW).link
    loser = link_record(db, player_rec("j"), now=NOW).link
    assert "espn:P1" in {c["internal_key"] for c in json.loads(loser.candidates_json)}
    db.add(CanonicalEntity(entity_type="player", sport="nfl", display_name="earlier write"))
    db.flush()
    for _ in range(2):
        with pytest.raises(service.TargetOccupied):
            service.confirm_link(db, loser.id, "espn:P1", actor_user_id=5, now=NOW)
    assert (loser.status, loser.internal_key, loser.locked) == ("quarantined", None, False)
    assert (winner.status, winner.internal_key) == ("auto", "espn:P1")
    assert [e.event for e in events(db, loser)].count("target_occupied") == 1
    assert count(db, CanonicalEntity) == 1
