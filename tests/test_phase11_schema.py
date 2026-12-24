"""Phase 11 schema, settings and registry-isolation tests (plan 11-03)."""
from datetime import datetime

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import DatabaseError, IntegrityError

from src.core.migrations import upgrade_to_head
from src.models import (
    AnalyticsValue, Game, ProviderIdLink, ProviderJob,
)
from tests._pgdb import file_engine, session_factory

NEW_TABLES = {
    "provider_id_links", "provider_link_events", "canonical_entities", "analytics_values",
    "provider_jobs", "provider_health", "provider_health_events", "provider_budget_ledger",
    "scheduler_leases", "settlement_mismatches", "settlement_mismatch_events", "user_roles",
    "role_audit",
}

NOW = datetime(2026, 1, 1)


def _job(status, key="p0"):
    return ProviderJob(provider="fx", job_type="t", partition_key=key, status=status, run_after=NOW)


def _analytics(**kw):
    base = dict(
        metric_key="m", calc_version=1, source_key="s", sport="nfl", entity_type="player",
        entity_key="espn:1", scope="game", period_key="g1", version=1, value_num=1.0,
        content_hash="h", fetched_at=NOW, available_at=NOW,
    )
    base.update(kw)
    return AnalyticsValue(**base)


def _link(provider="fx", sport="nfl", pkey="a", internal="espn:1", status="auto", etype="player"):
    return ProviderIdLink(
        provider=provider, sport=sport, entity_type=etype, provider_key=pkey,
        internal_key=internal, status=status, match_rule="exact_profile",
    )


def test_tables_exist(tmp_path):
    eng = file_engine(tmp_path)
    assert NEW_TABLES <= set(inspect(eng).get_table_names())


def test_game_espn_id_still_unique():
    assert Game.__table__.c.espn_id.unique is True


def test_partial_unique_index_blocks_second_active_job(tmp_path):
    eng = file_engine(tmp_path)
    with eng.connect() as c:
        sql = c.execute(text("SELECT indexdef FROM pg_indexes WHERE schemaname='public' AND indexname='uq_provider_jobs_active'")).scalar()
    assert sql and "'failed'" in sql
    with session_factory(eng)() as db:
        db.add(_job("queued"))
        db.commit()
        db.add(_job("failed"))
        with pytest.raises(IntegrityError):
            db.commit()


def test_succeeded_job_allows_new_row(tmp_path):
    eng = file_engine(tmp_path)
    with session_factory(eng)() as db:
        db.add(_job("succeeded"))
        db.commit()
        db.add(_job("queued"))
        db.commit()
        assert db.query(ProviderJob).count() == 2


def test_analytics_unique_key_includes_sport_and_source(tmp_path):
    eng = file_engine(tmp_path)
    with session_factory(eng)() as db:
        db.add(_analytics())
        db.add(_analytics(sport="nba"))
        db.add(_analytics(source_key="s2"))
        db.commit()
        db.add(_analytics())
        with pytest.raises(IntegrityError):
            db.commit()


def test_analytics_available_at_not_null(tmp_path):
    eng = file_engine(tmp_path)
    with session_factory(eng)() as db:
        db.add(_analytics(available_at=None))
        with pytest.raises(IntegrityError):
            db.commit()


def test_analytics_values_append_only_triggers(tmp_path):
    eng = file_engine(tmp_path)
    with session_factory(eng)() as db:
        db.add(_analytics())
        db.commit()
    with pytest.raises((DatabaseError, IntegrityError), match="append-only"):
        with eng.begin() as c:
            c.execute(text("UPDATE analytics_values SET value_num = 2"))
    with pytest.raises((DatabaseError, IntegrityError), match="append-only"):
        with eng.begin() as c:
            c.execute(text("DELETE FROM analytics_values"))
    with eng.connect() as c:
        assert c.execute(text("SELECT value_num FROM analytics_values")).scalar() == 1.0


def test_baseline_upgrade_idempotent(tmp_path):
    eng = file_engine(tmp_path)
    upgrade_to_head(eng.url)
    upgrade_to_head(eng.url)
    with eng.connect() as c:
        indexes = set(c.execute(text("SELECT indexname FROM pg_indexes WHERE schemaname='public'")).scalars())
        triggers = set(c.execute(text("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal")).scalars())
    assert {"uq_provider_jobs_active", "uq_provider_player_target"} <= indexes
    assert {"trg_analytics_values_no_update", "trg_analytics_values_no_delete"} <= triggers


def test_baseline_active_job_index_survives_upgrade_with_rows(tmp_path):
    """Keep row preservation and partial-index semantics from the retired repair test."""
    eng = file_engine(tmp_path)
    with session_factory(eng)() as db:
        db.add(_job("queued"))
        db.commit()
    upgrade_to_head(eng.url)
    upgrade_to_head(eng.url)
    with eng.connect() as c:
        sql = c.execute(text("SELECT indexdef FROM pg_indexes WHERE schemaname='public' "
                             "AND indexname='uq_provider_jobs_active'")).scalar_one()
        assert c.execute(text("SELECT status FROM provider_jobs")).scalar_one() == "queued"
    assert "'failed'" in sql


def test_active_player_target_unique_per_provider_and_sport(tmp_path):
    eng = file_engine(tmp_path)
    factory = session_factory(eng)
    with factory() as db:
        db.add(_link(pkey="a"))
        db.commit()
        db.add(_link(pkey="b"))  # same target, same provider+sport
        with pytest.raises(IntegrityError):
            db.commit()
    with factory() as db:
        db.add(_link(provider="other", pkey="a"))
        db.add(_link(sport="nba", pkey="a"))
        db.add(_link(pkey="c", status="quarantined"))
        db.add(_link(pkey="d", status="quarantined"))
        db.add(_link(pkey="t1", internal="espn:T", etype="team"))
        db.commit()
    with factory() as db:
        # Phase 31: game/team targets are unique per provider too (uq_provider_game_team_target)
        db.add(_link(pkey="t2", internal="espn:T", etype="team"))
        with pytest.raises(IntegrityError):
            db.commit()


# ---------------------------------------------------------------------------
# Task 2: settings and registry isolation
# ---------------------------------------------------------------------------
from src.config.settings import Settings  # noqa: E402


def test_admin_emails_set_normalises():
    s = Settings(admin_emails="A@x.com, b@Y.com ,,")
    assert s.admin_emails_set == frozenset({"a@x.com", "b@y.com"})
    assert Settings(admin_emails="").admin_emails_set == frozenset()
    assert isinstance(Settings.model_fields["admin_emails"].annotation, type)
    assert Settings.model_fields["admin_emails"].annotation is str


def test_settings_accepts_admin_emails_env(monkeypatch):
    monkeypatch.setenv("ADMIN_EMAILS", "a@x.com,b@y.com")
    assert Settings().admin_emails_set == frozenset({"a@x.com", "b@y.com"})


def test_provider_flags_default_false(monkeypatch):
    for k in ("NFLVERSE_ENABLED", "SPORTRADAR_ENABLED", "NBA_STATS_ENABLED"):
        monkeypatch.delenv(k, raising=False)
    s = Settings(_env_file=None)
    assert (s.nflverse_enabled, s.sportradar_enabled, s.nba_stats_enabled) == (False, False, False)
    assert s.scheduler_lease_ttl_seconds == 60 and s.provider_job_default_max_attempts == 3


def test_registry_isolation_fixture_tolerates_missing_modules(monkeypatch):
    from tests._registries import import_registry, snapshot_registries
    # absent dotted parent
    assert import_registry("src.nonexistent_pkg_p11.registry") is None
    # absent child under an existing parent
    assert import_registry("src.analytics_absent_p11") is None
    assert import_registry("src.core.absent_child_p11") is None
    assert snapshot_registries(("src.nonexistent_pkg_p11.registry",)) == []


def test_registry_present_with_state_is_snapshotted_and_restored(tmp_path, monkeypatch):
    pkg = tmp_path / "p11_reg_ok"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "registry.py").write_text(
        "STATE = {'a': 1}\n"
        "def snapshot_state():\n    return dict(STATE)\n"
        "def restore_state(s):\n    STATE.clear(); STATE.update(s)\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    from tests._registries import restore_registries, snapshot_registries
    saved = snapshot_registries(("p11_reg_ok.registry",))
    assert len(saved) == 1
    mod = saved[0][0]
    mod.STATE["b"] = 2
    restore_registries(saved)
    assert mod.STATE == {"a": 1}


def test_registry_with_unrelated_broken_import_reraises(tmp_path, monkeypatch):
    pkg = tmp_path / "p11_reg_broken"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "registry.py").write_text("import definitely_not_a_real_dependency_p11\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    from tests._registries import import_registry
    with pytest.raises(ModuleNotFoundError) as ei:
        import_registry("p11_reg_broken.registry")
    assert ei.value.name == "definitely_not_a_real_dependency_p11"
