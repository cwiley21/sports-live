"""Admin ID review API (11-21 Task 1)."""
import json
import threading
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

import main
from src.config import settings
from src.linking.service import link_record
from src.models import CanonicalEntity, Player, ProviderIdLink, ProviderLinkEvent
from tests._admin_helpers import HDR, add_user, bearer, override_db
from tests._pgdb import file_engine, session_factory
from tests.test_link_matchers import db  # noqa: F401  (seeded in-memory db fixture)
from tests.test_provider_links import NOW, locked_link, player_rec


@pytest.fixture
def env(db, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    admin = add_user(db, "boss", ["admin"])
    get_db = override_db(main.app, sessionmaker(bind=db.get_bind(), expire_on_commit=False))
    yield db, admin, TestClient(main.app), {**HDR, **bearer(db, admin)}
    main.app.dependency_overrides.pop(get_db, None)


def _quarantine(db, case_id):
    link = link_record(db, player_rec(case_id), now=NOW).link
    assert link.status == "quarantined"
    db.commit()
    return link


def test_queue_lists_quarantined_not_auto(env):
    db, _, client, h = env
    link_record(db, player_rec("a"), now=NOW)  # auto link: must not be listed
    c, d = _quarantine(db, "c"), _quarantine(db, "d")
    body = client.get("/admin/links", headers=h).json()
    assert body["total"] == 2 and body["page"] == 1 and body["page_size"] == 50
    assert [i["id"] for i in body["items"]] == [c.id, d.id]  # oldest first
    first = body["items"][0]
    assert first["entity_type"] == "player" and first["provider"] == "fixture_b"
    assert first["candidate_count"] == 2 and first["has_unreviewed_conflict"] is False
    assert first["name"] and first["status"] == "quarantined"
    only = client.get("/admin/links", params={"provider": "fixture_b", "sport": "nfl",
                                              "entity_type": "player"}, headers=h).json()
    assert only["total"] == 2
    assert client.get("/admin/links", params={"entity_type": "team"}, headers=h).json()["total"] == 0
    alias = client.get("/admin/links", params={"provider": "the_odds_api"}, headers=h).json()
    assert alias["total"] == 0


def test_pagination_exact_total_page_size_50(env):
    db, _, client, h = env
    for i in range(60):
        db.add(ProviderIdLink(provider="fixture_b", sport="nfl", entity_type="player",
                              provider_key=f"SYN-{i:03d}", status="quarantined", match_rule="none"))
    db.commit()
    p1 = client.get("/admin/links", headers=h).json()
    p2 = client.get("/admin/links", params={"page": 2}, headers=h).json()
    assert p1["total"] == p2["total"] == 60
    assert len(p1["items"]) == 50 and len(p2["items"]) == 10
    assert not {i["id"] for i in p1["items"]} & {i["id"] for i in p2["items"]}
    assert client.get("/admin/links", params={"page": 0}, headers=h).status_code == 422


def test_confirm_requires_listed_candidate(env):
    db, admin, client, h = env
    link = _quarantine(db, "c")
    detail = client.get(f"/admin/links/{link.id}", headers=h).json()
    keys = [c["internal_key"] for c in detail["candidates"]]
    assert 0 < len(keys) <= 3 and detail["candidates"][0]["matched_on"] is not None
    assert detail["can_create_new"] is True and detail["conflict"] is None
    assert detail["provider_record"]["ids"][0] == {"label": "Provider ID", "value": link.provider_key}
    bad = client.post(f"/admin/links/{link.id}/confirm", json={"candidate_internal_key": "espn:N1"}, headers=h)
    assert bad.status_code == 422 and bad.json()["error"] == "not_a_candidate"
    too_long = client.post(f"/admin/links/{link.id}/confirm",
                           json={"candidate_internal_key": "x" * 81}, headers=h)
    assert too_long.status_code == 422
    ok = client.post(f"/admin/links/{link.id}/confirm", json={"candidate_internal_key": keys[0]}, headers=h)
    assert ok.status_code == 200
    assert ok.json() == {"id": link.id, "status": "confirmed", "internal_key": keys[0]}
    db.expire_all()
    row = db.get(ProviderIdLink, link.id)
    assert row.locked is True and row.decided_by == admin.id and row.match_rule == "manual"


def test_second_decision_409(env):
    db, _, client, h = env
    link = _quarantine(db, "c")
    key = json.loads(link.candidates_json)[0]["internal_key"]
    assert client.post(f"/admin/links/{link.id}/confirm", json={"candidate_internal_key": key},
                       headers=h).status_code == 200
    for path, body in ((f"/admin/links/{link.id}/confirm", {"candidate_internal_key": key}),
                       (f"/admin/links/{link.id}/reject", None), (f"/admin/links/{link.id}/create", None)):
        r = client.post(path, json=body, headers=h) if body else client.post(path, headers=h)
        assert r.status_code == 409 and r.json()["error"] == "already_decided", path


def test_create_new_player_not_game(env):
    db, admin, client, h = env
    before = db.scalar(select(func.count()).select_from(Player))
    link = _quarantine(db, "d")
    r = client.post(f"/admin/links/{link.id}/create", headers=h)
    assert r.status_code == 200 and r.json()["status"] == "created"
    assert r.json()["internal_key"].startswith("canon:")
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(Player)) == before
    assert db.scalar(select(func.count()).select_from(CanonicalEntity)) == 1
    game = ProviderIdLink(provider="fixture_b", sport="nfl", entity_type="game", provider_key="B-GX",
                          status="quarantined", match_rule="none", candidates_json="[]")
    db.add(game)
    db.commit()
    detail = client.get(f"/admin/links/{game.id}", headers=h).json()
    assert detail["can_create_new"] is False and detail["candidates"] == []
    r = client.post(f"/admin/links/{game.id}/create", headers=h)
    assert r.status_code == 422 and r.json()["error"] == "create_not_allowed"


def test_conflict_listed_and_review_clears_flag_only(env):
    db, admin, client, h = env
    link = locked_link(db)
    link_record(db, player_rec("e", position="TE"), now=NOW)
    db.commit()
    assert link.conflict
    body = client.get("/admin/links", headers=h).json()
    item = next(i for i in body["items"] if i["id"] == link.id)
    assert item["has_unreviewed_conflict"] is True and item["status"] == "confirmed"
    assert client.get("/admin/links", params={"conflicts_only": "true"}, headers=h).json()["total"] == 1
    conflict = client.get(f"/admin/links/{link.id}", headers=h).json()["conflict"]
    assert conflict["manual_internal_id"] == "P1" and conflict["manual_internal_name"]
    assert conflict["reviewed"] is False and "position" in conflict["changed_fields"]
    before = (link.status, link.internal_key, link.locked, link.decided_by)
    r = client.post(f"/admin/links/{link.id}/review-conflict", headers=h)
    assert r.status_code == 200 and r.json() == {"id": link.id, "conflict_reviewed": True}
    db.expire_all()
    row = db.get(ProviderIdLink, link.id)
    assert before == (row.status, row.internal_key, row.locked, row.decided_by)
    assert client.get("/admin/links", headers=h).json()["total"] == 0
    assert client.get(f"/admin/links/{link.id}", headers=h).json()["conflict"]["reviewed"] is True
    again = client.post(f"/admin/links/{link.id}/review-conflict", headers=h)
    assert again.status_code == 409 and again.json()["error"] == "no_conflict"
    plain = _quarantine(db, "d")
    assert client.post(f"/admin/links/{plain.id}/review-conflict", headers=h).json()["error"] == "no_conflict"


def test_unknown_link_404(env):
    _, _, client, h = env
    assert client.get("/admin/links/9999", headers=h).json()["error"] == "not_found"
    for tail, body in (("confirm", {"candidate_internal_key": "espn:P1"}), ("reject", None),
                       ("create", None), ("review-conflict", None)):
        r = client.post(f"/admin/links/9999/{tail}", json=body, headers=h) if body \
            else client.post(f"/admin/links/9999/{tail}", headers=h)
        assert r.status_code == 404 and r.json()["error"] == "not_found", tail


@pytest.fixture
def filedb(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    factory = session_factory(file_engine(tmp_path))
    seed = factory()
    admin = add_user(seed, "boss", ["admin"])
    other = add_user(seed, "boss2", ["admin"])
    headers = ({**HDR, **bearer(seed, admin)}, {**HDR, **bearer(seed, other)})
    ids = []
    for key in ("SYN-1", "SYN-2"):
        link = ProviderIdLink(provider="fixture_b", sport="nfl", entity_type="player", provider_key=key,
                              status="quarantined", match_rule="none",
                              candidates_json=json.dumps([{"internal_key": "espn:P2"}]))
        seed.add(link)
        seed.flush()
        ids.append(link.id)
    seed.commit()
    seed.close()
    get_db = override_db(main.app, factory)
    yield factory, ids, headers
    main.app.dependency_overrides.pop(get_db, None)


def _race(calls):
    out, barrier = [], threading.Barrier(len(calls))

    def worker(fn):
        client = TestClient(main.app)
        barrier.wait()
        out.append(fn(client))

    threads = [threading.Thread(target=worker, args=(c,)) for c in calls]
    [t.start() for t in threads]
    [t.join(60) for t in threads]
    return out


def test_concurrent_decisions_one_winner(filedb):
    factory, ids, (h1, h2) = filedb
    link = ids[0]
    out = _race([
        lambda c: c.post(f"/admin/links/{link}/confirm", json={"candidate_internal_key": "espn:P2"}, headers=h1),
        lambda c: c.post(f"/admin/links/{link}/reject", headers=h2),
    ])
    assert sorted(r.status_code for r in out) == [200, 409]
    assert [r.json()["error"] for r in out if r.status_code == 409] == ["already_decided"]
    with factory() as s:
        assert s.scalar(select(func.count()).select_from(ProviderLinkEvent).where(
            ProviderLinkEvent.link_id == link, ProviderLinkEvent.event.in_(("confirmed", "rejected")))) == 1


def test_target_occupancy_race_one_winner(filedb):
    factory, (a, b), (h1, h2) = filedb
    out = _race([
        lambda c: c.post(f"/admin/links/{a}/confirm", json={"candidate_internal_key": "espn:P2"}, headers=h1),
        lambda c: c.post(f"/admin/links/{b}/confirm", json={"candidate_internal_key": "espn:P2"}, headers=h2),
    ])
    assert sorted(r.status_code for r in out) == [200, 409]
    assert [r.json()["error"] for r in out if r.status_code == 409] == ["target_occupied"]
    with factory() as s:
        rows = s.scalars(select(ProviderIdLink).where(ProviderIdLink.id.in_((a, b)))).all()
        assert sorted(r.status for r in rows) == ["confirmed", "quarantined"]
        assert [r.internal_key for r in rows if r.status == "confirmed"] == ["espn:P2"]
        loser = next(r for r in rows if r.status == "quarantined")
        assert s.scalar(select(func.count()).select_from(ProviderLinkEvent).where(
            ProviderLinkEvent.link_id == loser.id, ProviderLinkEvent.event == "target_occupied")) == 1


def test_team_key_only_records_show_linked_team_abbr(env):
    """A provider record that carries only a team key (Sportradar team uuid) shows the linked
    team's ESPN abbreviation, not the raw uuid; an unlinked key falls back to the raw key."""
    db, _, client, h = env
    team_uuid, unlinked_uuid = "583ed0ac-fb46-11e1-82cb-f4ce4684ea4c", "00000000-0000-0000-0000-000000000000"
    db.add(Player(sport="nba", espn_id="900001", name="Kings Player", current_team_id="23",
                  current_team_abbr="SAC"))
    db.add(ProviderIdLink(provider="sportradar", sport="nba", entity_type="team", provider_key=team_uuid,
                          internal_key="espn:23", status="auto", match_rule="crosswalk_id",
                          provider_snapshot_json=json.dumps({"name": "Kings", "team_abbr": "SAC"})))
    for key, team in (("p-linked", team_uuid), ("p-unlinked", unlinked_uuid)):
        db.add(ProviderIdLink(provider="sportradar", sport="nba", entity_type="player", provider_key=key,
                              status="quarantined", match_rule="exact_profile",
                              provider_snapshot_json=json.dumps(
                                  {"name": key, "team_key": team, "team_abbr": None, "position": "G"})))
    db.commit()
    items = {i["provider_key"]: i for i in
             client.get("/admin/links", params={"provider": "sportradar"}, headers=h).json()["items"]}
    assert items["p-linked"]["team"] == "SAC"
    assert items["p-unlinked"]["team"] == unlinked_uuid
    detail = client.get(f"/admin/links/{items['p-linked']['id']}", headers=h).json()
    assert detail["provider_record"]["team"] == "SAC"


def test_review_shows_provider_reported_position(env):
    """WR-05: an aligned snapshot shows the position the provider reported, not the app's."""
    db, _, client, h = env
    db.add(ProviderIdLink(provider="sportradar", sport="nba", entity_type="player", provider_key="p-aligned",
                          status="quarantined", match_rule="none",
                          provider_snapshot_json=json.dumps(
                              {"name": "Aligned", "position": "F", "provider_position": "G"})))
    db.add(ProviderIdLink(provider="sportradar", sport="nba", entity_type="player", provider_key="p-plain",
                          status="quarantined", match_rule="none",
                          provider_snapshot_json=json.dumps({"name": "Plain", "position": "C"})))
    db.commit()
    items = {i["provider_key"]: i for i in
             client.get("/admin/links", params={"provider": "sportradar"}, headers=h).json()["items"]}
    assert items["p-aligned"]["position"] == "G" and items["p-plain"]["position"] == "C"
    detail = client.get(f"/admin/links/{items['p-aligned']['id']}", headers=h).json()
    assert detail["provider_record"]["position"] == "G"
