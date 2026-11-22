from datetime import datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from src.models import (
    AnalyticsValue, CanonicalEntity, ProviderHealth, ProviderHealthEvent, ProviderBudgetLedger,
    ProviderIdLink, ProviderJob, ProviderLinkEvent,
)
from src.sportradar import purge
from tests._pgdb import file_engine, session_factory

NOW = datetime(2026, 11, 12, 12, 0, 0)


def _av(source, n):
    return AnalyticsValue(
        metric_key="m", calc_version=1, source_key=source, sport="nba", entity_type="player",
        entity_key=f"e{n}", scope="season", period_key="2026", version=1, value_num=1.0,
        content_hash="h", fetched_at=NOW, available_at=NOW,
    )


def _link(provider, key, status, decided_by=None, locked=False):
    return ProviderIdLink(
        provider=provider, sport="nba", entity_type="player", provider_key=key, status=status,
        match_rule="none", locked=locked, decided_by=decided_by,
        provider_snapshot_json='{"birth_date": "1999-02-28", "name": "X"}',
        candidates_json="[1]",
    )


@pytest.fixture
def env(tmp_path):
    engine = file_engine(tmp_path)
    Session = session_factory(engine)
    db = Session()
    db.add_all([_av("sportradar", i) for i in range(3)] + [_av("nflverse", i) for i in range(2)])
    for prov in ("sportradar", "espn"):
        db.add(ProviderJob(provider=prov, job_type="j", partition_key="p", run_after=NOW))
        db.add(ProviderHealth(provider=prov, job_type="j"))
        db.add(ProviderHealthEvent(provider=prov, job_type="j", outcome="success", at=NOW))
    db.add(ProviderBudgetLedger(provider="sportradar", period_key="2026-11", purpose="x", units_used=5))
    undecided = _link("sportradar", "u1", "quarantined")
    decided = _link("sportradar", "d1", "confirmed", decided_by=1, locked=True)
    other = _link("espn", "o1", "quarantined")
    db.add_all([undecided, decided, other])
    db.flush()
    db.add_all([ProviderLinkEvent(link_id=undecided.id, event="e"),
                ProviderLinkEvent(link_id=decided.id, event="e"),
                ProviderLinkEvent(link_id=other.id, event="e")])
    db.commit()
    yield engine, db
    db.close()
    engine.dispose()


def _triggers(db):
    return {r[0] for r in db.execute(text(
        "SELECT tgname FROM pg_trigger "
        "WHERE tgrelid = 'analytics_values'::regclass AND NOT tgisinternal"
    ))}


def _count(db, table, where="1=1"):
    return db.execute(text(f"SELECT COUNT(*) FROM {table} WHERE {where}")).scalar()


def test_purge_deletes_only_sportradar_values(env):
    _, db = env
    counts = purge.purge_sportradar_data(db)
    db.commit()
    assert counts["analytics_values"] == 3
    assert _count(db, "analytics_values", "source_key='sportradar'") == 0
    assert _count(db, "analytics_values", "source_key='nflverse'") == 2


def test_triggers_survive_and_still_abort(env):
    _, db = env
    purge.purge_sportradar_data(db)
    db.commit()
    assert {"trg_analytics_values_no_update", "trg_analytics_values_no_delete"} <= _triggers(db)
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(text("DELETE FROM analytics_values WHERE source_key='nflverse'"))
    db.rollback()
    assert _count(db, "analytics_values") == 2


def test_failure_midway_keeps_triggers_and_rows(env, monkeypatch):
    _, db = env

    def boom(conn):
        raise RuntimeError("injected")

    monkeypatch.setattr(purge, "_delete_analytics_values", boom)
    with pytest.raises(RuntimeError):
        purge.purge_sportradar_data(db)
    db.rollback()
    assert {"trg_analytics_values_no_update", "trg_analytics_values_no_delete"} <= _triggers(db)
    assert _count(db, "analytics_values") == 5


def test_failure_after_delete_rolls_everything_back(env, monkeypatch):
    _, db = env

    def boom(conn):
        raise RuntimeError("injected")

    monkeypatch.setattr(purge, "_delete_provider_rows", boom)
    with pytest.raises(RuntimeError):
        purge.purge_sportradar_data(db)
    db.rollback()
    assert _count(db, "analytics_values") == 5
    assert "trg_analytics_values_no_delete" in _triggers(db)


def test_sql_failure_restores_protection_without_rolling_back_caller(env, monkeypatch):
    """DDL and deletes roll back to our savepoint even when SQL aborts it."""
    _, db = env
    prior = CanonicalEntity(entity_type="team", sport="nba", display_name="Caller work")
    db.add(prior)
    db.flush()

    def boom(conn):
        conn.execute(text("SELECT missing_purge_column"))

    monkeypatch.setattr(purge, "_delete_provider_rows", boom)
    with pytest.raises(DBAPIError):
        purge.purge_sportradar_data(db)
    # No caller rollback is needed to recover the failed SQL transaction.
    assert _count(db, "analytics_values") == 5
    assert "trg_analytics_values_no_delete" in _triggers(db)
    assert db.get(CanonicalEntity, prior.id).display_name == "Caller work"
    db.commit()
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(text("DELETE FROM analytics_values"))
    db.rollback()


def test_provider_rows(env):
    _, db = env
    purge.purge_sportradar_data(db)
    db.commit()
    for t in ("provider_jobs", "provider_health", "provider_health_events"):
        assert _count(db, t, "provider='sportradar'") == 0
        assert _count(db, t, "provider='espn'") == 1
    assert _count(db, "provider_budget_ledger", "provider='sportradar'") == 1


def test_links(env):
    _, db = env
    purge.purge_sportradar_data(db)
    db.commit()
    keys = {r[0] for r in db.execute(text("SELECT provider_key FROM provider_id_links"))}
    assert keys == {"d1", "o1"}
    snap = db.execute(text(
        "SELECT provider_snapshot_json, candidates_json FROM provider_id_links WHERE provider_key='d1'")).one()
    assert snap == (None, None)
    other = db.execute(text(
        "SELECT provider_snapshot_json FROM provider_id_links WHERE provider_key='o1'")).scalar()
    assert "birth_date" in other
    assert _count(db, "provider_link_events") == 2


def test_second_run_is_noop(env):
    _, db = env
    purge.purge_sportradar_data(db)
    db.commit()
    again = purge.purge_sportradar_data(db)
    db.commit()
    assert all(v == 0 for v in again.values()), again


def test_purge_command_constant():
    assert "purge-sportradar --yes" in purge.PURGE_COMMAND


def test_purge_scrubs_conflict_event_snapshots(env):
    """CR-03: conflict_logged events on decided links carry the incoming vendor snapshot."""
    from src.linking.records import ProviderRecord
    from src.linking.service import link_record
    _, db = env
    rec = ProviderRecord(provider="sportradar", sport="nba", entity_type="player", provider_key="c1",
                         name="Vendor Snapshot Name", position="G")
    link = link_record(db, rec, now=NOW).link
    link.status, link.locked, link.decided_by, link.internal_key = "rejected", True, 1, None
    db.flush()
    changed = ProviderRecord(provider="sportradar", sport="nba", entity_type="player", provider_key="c1",
                             name="Vendor Snapshot Name", position="F")
    assert link_record(db, changed, now=NOW).conflict_logged
    db.commit()
    assert _count(db, "provider_link_events", "detail_json LIKE '%Vendor Snapshot Name%'") >= 1
    counts = purge.purge_sportradar_data(db)
    db.commit()
    assert counts["provider_link_events_scrubbed"] >= 1
    assert _count(db, "provider_link_events", "detail_json LIKE '%Vendor Snapshot Name%'") == 0
    left = db.execute(text(
        "SELECT e.event, e.detail_json FROM provider_link_events e JOIN provider_id_links l "
        "ON l.id = e.link_id WHERE l.provider = 'sportradar'")).all()
    assert left and all(d is None for _, d in left)
    assert "conflict_logged" in {e for e, _ in left}  # decision trail kept, payload gone
    other = db.execute(text(
        "SELECT COUNT(*) FROM provider_link_events e JOIN provider_id_links l ON l.id = e.link_id "
        "WHERE l.provider = 'espn'")).scalar()
    assert other == 1


def test_purge_renames_canonical_entities_created_from_sportradar(env):
    _, db = env
    sr = _link("sportradar", "c1", "created", decided_by=1)
    espn = _link("espn", "c2", "created", decided_by=1)
    db.add_all([sr, espn])
    db.flush()
    sr_ent = CanonicalEntity(entity_type="player", sport="nba", display_name="Real SR Name",
                             created_by_link_id=sr.id)
    espn_ent = CanonicalEntity(entity_type="player", sport="nba", display_name="Kept Name",
                               created_by_link_id=espn.id)
    db.add_all([sr_ent, espn_ent])
    db.commit()
    counts = purge.purge_sportradar_data(db)
    db.commit()
    db.refresh(sr_ent)
    db.refresh(espn_ent)
    assert counts["canonical_entities_renamed"] == 1
    assert sr_ent.display_name == f"Purged Sportradar entity {sr_ent.id}"
    assert espn_ent.display_name == "Kept Name"
    again = purge.purge_sportradar_data(db)
    db.commit()
    assert again["canonical_entities_renamed"] == 0
