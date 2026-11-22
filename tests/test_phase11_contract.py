"""Whole-phase static contract for Phase 11 (plan 11-28). No production changes."""
import re
import subprocess
from pathlib import Path

from sqlalchemy import text

from src.config.settings import Settings
from src.providers import registry
from src.settlement.policy import SETTLEMENT_SOURCE
from tests._pgdb import file_engine
from tests.test_admin_guard import _admin_endpoints, _violations, prod  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
BASELINE_COMMIT = "05ba388"  # Phase 11 start (see 11-BASELINE.md)


def test_settlement_source_unchanged():
    assert dict(SETTLEMENT_SOURCE) == {"nfl": "espn", "nba": "espn", "mlb": "espn"}


def test_settlement_modules_do_not_mention_providers():
    # settlement/mismatch.py is the non-authoritative D-08 comparator (11-14) and legitimately
    # imports the provider registry; the authoritative settlement path must not.
    authoritative = [ROOT / "src" / "settlement" / "policy.py", ROOT / "src" / "settlement" / "__init__.py",
                     ROOT / "src" / "core" / "resolution.py"]
    for path in authoritative:
        src = path.read_text(encoding="utf-8")
        assert not re.search(r"^\s*(from|import)\s+src\.providers", src, re.M), path.name


def test_all_admin_routes_guarded(prod):  # noqa: F811
    import main
    db, users, _ = prod
    assert len(_admin_endpoints(main.app)) >= 15
    assert _violations(main.app, db, users) == []


def test_analytics_append_only_triggers_present(tmp_path):
    eng = file_engine(tmp_path)
    with eng.connect() as c:
        for name in ("trg_analytics_values_no_update", "trg_analytics_values_no_delete"):
            assert c.execute(text("SELECT 1 FROM pg_trigger WHERE NOT tgisinternal AND tgname=:n"), {"n": name}).first()


def test_active_job_index_covers_failed(tmp_path):
    eng = file_engine(tmp_path)
    with eng.connect() as c:
        sql = c.execute(text("SELECT indexdef FROM pg_indexes WHERE schemaname='public' AND indexname='uq_provider_jobs_active'")).scalar()
    assert sql and "'failed'" in sql


def test_admin_emails_is_str_and_provider_flags_default_false(monkeypatch):
    assert Settings.model_fields["admin_emails"].annotation is str
    for k in ("NFLVERSE_ENABLED", "SPORTRADAR_ENABLED", "NBA_STATS_ENABLED"):
        monkeypatch.delenv(k, raising=False)
    s = Settings(_env_file=None)
    assert (s.nflverse_enabled, s.sportradar_enabled, s.nba_stats_enabled) == (False, False, False)


def test_default_registry_provider_set():
    registry.restore_state({"specs": {}, "aliases": {}, "loaded": False})
    registry.ensure_loaded()
    assert {p.key for p in registry.all_providers()} == {"espn", "nflverse", "odds_api", "sportradar", "nba_stats"}


def test_no_fixture_providers_in_src():
    for path in (ROOT / "src").rglob("*"):
        if "__pycache__" in path.parts:
            continue
        assert "fixture" not in path.name.lower(), path
    pkgs = {p.name for p in (ROOT / "src" / "providers").iterdir() if p.is_dir() and p.name != "__pycache__"}
    # Phase 14 adds the stats.nba.com provider package (src/providers/stats_nba).
    assert pkgs == {"espn", "nflverse", "odds_api", "sportradar", "stats_nba"}


def test_no_new_dependencies():
    from tests._dependency_gate import unapproved_new_dependencies

    assert unapproved_new_dependencies(BASELINE_COMMIT) == set()
