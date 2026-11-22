"""Admin settlement mismatch API (11-21 Task 2)."""
import threading

import pytest
from fastapi.testclient import TestClient

import main
from src.config import settings
from src.models import ProviderHealth, SettlementMismatch, SettlementMismatchEvent
from tests import providers_fixture
from tests._admin_helpers import HDR, add_user, bearer, override_db
from tests.test_settlement_mismatch import (  # noqa: F401  (env = seeded temp-file DB factory)
    NOW, _compare, _count, _dump, _nba_finals, env,
)


@pytest.fixture
def api(env, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    restore = providers_fixture.install()
    with env() as s:
        admin = add_user(s, "boss", ["admin"])
        other = add_user(s, "boss2", ["admin"])
        headers = ({**HDR, **bearer(s, admin)}, {**HDR, **bearer(s, other)})
        admin_id = admin.id
    get_db = override_db(main.app, env)
    yield env, TestClient(main.app), headers, admin_id
    main.app.dependency_overrides.pop(get_db, None)
    restore()


def test_default_open_filter_and_all(api):
    factory, client, (h, _), _ = api
    _compare(factory, _nba_finals())
    first = client.get("/admin/mismatches", headers=h).json()["items"]
    assert len(first) == 1
    item = first[0]
    assert item["mismatch_status"] == "open" and item["sport"] == "nba" and item["espn_game_id"] == "G2"
    assert item["espn_final"] == {"home_score": 110, "away_score": 104}
    assert item["other_final"] == {"home_score": 110, "away_score": 101}
    assert item["other_provider"] == "fixture_b" and item["other_provider_label"] == "Fixture B"
    assert item["home"] and item["away"] and item["updated_by"] is None and item["detected_at"]
    client.post(f"/admin/mismatches/{item['id']}/status", json={"status": "dismissed"}, headers=h)
    assert client.get("/admin/mismatches", headers=h).json()["items"] == []
    assert len(client.get("/admin/mismatches", params={"status": "all"}, headers=h).json()["items"]) == 1
    assert len(client.get("/admin/mismatches", params={"status": "dismissed"}, headers=h).json()["items"]) == 1
    assert client.get("/admin/mismatches", params={"status": "bogus"}, headers=h).status_code == 422


def test_has_any_comparison_flag(api):
    factory, client, (h, _), _ = api
    assert client.get("/admin/mismatches", headers=h).json() == {"has_any_comparison": False, "items": []}
    with factory() as s:
        s.add(ProviderHealth(provider="fixture_b", job_type="compare_finals"))
        s.commit()
    assert client.get("/admin/mismatches", headers=h).json()["has_any_comparison"] is True
    with factory() as s:
        s.query(ProviderHealth).delete()
        s.commit()
    assert client.get("/admin/mismatches", headers=h).json()["has_any_comparison"] is False
    _compare(factory, _nba_finals())
    assert client.get("/admin/mismatches", headers=h).json()["has_any_comparison"] is True


def test_status_transitions_and_actor(api):
    factory, client, (h, _), admin_id = api
    _compare(factory, _nba_finals())
    mid = client.get("/admin/mismatches", headers=h).json()["items"][0]["id"]
    url = f"/admin/mismatches/{mid}/status"
    r = client.post(url, json={"status": "acknowledged"}, headers=h)
    assert r.status_code == 200 and r.json()["mismatch_status"] == "acknowledged"
    assert r.json()["updated_by"] == "boss"
    dup = client.post(url, json={"status": "acknowledged"}, headers=h)
    assert dup.status_code == 409 and dup.json()["error"] == "invalid_transition"
    back = client.post(url, json={"status": "open"}, headers=h)
    assert back.status_code == 200 and back.json()["mismatch_status"] == "open"
    assert client.post(url, json={"status": "bogus"}, headers=h).status_code == 422
    missing = client.post("/admin/mismatches/9999/status", json={"status": "open"}, headers=h)
    assert missing.status_code == 404 and missing.json()["error"] == "not_found"
    with factory() as s:
        events = s.query(SettlementMismatchEvent).order_by(SettlementMismatchEvent.id).all()
        assert [(e.from_status, e.to_status, e.actor_user_id) for e in events] == [
            ("open", "acknowledged", admin_id), ("acknowledged", "open", admin_id)]


def test_status_change_does_not_touch_settlement(api):
    factory, client, (h, _), _ = api
    _compare(factory, _nba_finals())
    before = _dump(factory)
    mid = client.get("/admin/mismatches", headers=h).json()["items"][0]["id"]
    for status in ("acknowledged", "dismissed", "open"):
        assert client.post(f"/admin/mismatches/{mid}/status", json={"status": status},
                           headers=h).status_code == 200
    assert _dump(factory) == before


def test_concurrent_transition_one_winner(api):
    factory, _, (h1, h2), _ = api
    _compare(factory, _nba_finals())
    with factory() as s:
        mid = s.query(SettlementMismatch).one().id
    out, barrier = [], threading.Barrier(2)

    def worker(headers):
        client = TestClient(main.app)
        barrier.wait()
        out.append(client.post(f"/admin/mismatches/{mid}/status", json={"status": "acknowledged"},
                               headers=headers))

    threads = [threading.Thread(target=worker, args=(x,)) for x in (h1, h2)]
    [t.start() for t in threads]
    [t.join(60) for t in threads]
    assert sorted(r.status_code for r in out) == [200, 409]
    assert [r.json()["error"] for r in out if r.status_code == 409] == ["invalid_transition"]
    with factory() as s:
        assert s.query(SettlementMismatchEvent).count() == 1
