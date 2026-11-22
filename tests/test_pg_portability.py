"""Exercise PostgreSQL behavior that SQLite accepts or interprets differently."""
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DataError

from src.config import settings
from src.config.settings import Settings
from src.core import roles
from src.core.text_limits import COLUMN_LIMITS, clip
from src.models import (CanonicalEntity, LLMAdviceCache, Player, ProviderHealth,
                        ProviderHealthEvent, ProviderIdLink, ProviderJob, User, UserRole)


def test_engine_timezone_is_utc(pg_db_engine):
    with pg_db_engine.connect() as conn:
        assert conn.scalar(text("SHOW timezone")) == "UTC"
        now = conn.scalar(text("SELECT CURRENT_TIMESTAMP AT TIME ZONE 'UTC'"))
        assert abs((now - datetime.now(timezone.utc).replace(tzinfo=None)).total_seconds()) < 1


@pytest.mark.asyncio
async def test_fetched_at_is_naive_utc_even_if_session_tz_differs(pg_session, monkeypatch):
    import main
    source = SimpleNamespace(get_game_summary=AsyncMock(return_value={
        "homeTeam": {"name": "Home"}, "awayTeam": {"name": "Away"}}))
    monkeypatch.setattr(main, "_source_for", lambda sport: source)
    monkeypatch.setattr(main.odds_data, "fetch_game_odds", AsyncMock(return_value={
        "home_ml_odds": -110, "source": "test"}))
    # Transaction-local setting cannot leak when commit returns a pooled connection.
    pg_session.execute(text("SET LOCAL TIME ZONE 'America/Chicago'"))
    try:
        before = datetime.now(timezone.utc).replace(tzinfo=None)
        row = await main._refresh_game_odds("pg_timezone", "nfl", pg_session)
        after = datetime.now(timezone.utc).replace(tzinfo=None)
        assert row.fetched_at.tzinfo is None
        assert before <= row.fetched_at <= after
    finally:
        pg_session.rollback()
        pg_session.execute(text("SET TIME ZONE 'UTC'"))
        pg_session.commit()


def test_search_players_case_insensitive_fold(pg_session):
    from src.data.player_queries import search_players
    from src.ingest.parse_util import fold_name
    pg_session.add(Player(espn_id="pg_mahomes", sport="nfl", name="Patrick Mahomes",
                          search_name=fold_name("Patrick Mahomes")))
    pg_session.commit()
    for query in ("MAHOMES", "mAhOmEs"):
        assert search_players(pg_session, query)[0]["espn_id"] == "pg_mahomes"


def test_identity_last_name_like_uses_folded_names(pg_session):
    from src.ingest.parse_util import fold_name
    from src.sportradar.identity import _app_has_player
    birth = date(1990, 1, 2)
    pg_session.add(Player(espn_id="pg_basketball", sport="nba", name="Patrick Smith",
                          search_name=fold_name("Patrick Smith"), birth_date=birth))
    pg_session.commit()
    assert _app_has_player(pg_session, fold_name("PAT SMITH"), birth)
    assert not _app_has_player(pg_session, fold_name("PAT JONES"), birth)


def test_revoke_last_admin_guard_boolean_sql(pg_session):
    active, inactive, dev, null = [User(username=name, email=f"{name}@example.invalid",
        oauth_provider=provider, is_active=enabled) for name, provider, enabled in (
            ("active", "google", True), ("inactive", "google", False),
            ("developer", "dev", True), ("nullactive", "google", True))]
    pg_session.add_all([active, inactive, dev, null])
    pg_session.flush()
    for user in (active, inactive, dev, null):
        pg_session.add(UserRole(user_id=user.id, role="admin", source="cli"))
    pg_session.commit()
    pg_session.execute(text("UPDATE users SET is_active=NULL WHERE id=:id"), {"id": null.id})
    pg_session.commit()
    assert roles.active_admin_count(pg_session) == 2
    roles.revoke_role(pg_session, target_user_id=inactive.id, role="admin", actor_user_id=None, source="cli")
    assert roles.active_admin_count(pg_session) == 2


def test_purge_note_concatenation(pg_session):
    from src.sportradar.purge import _purge_links
    link = ProviderIdLink(provider="sportradar", sport="nba", entity_type="player",
                          provider_key="pg_purge", internal_key="canon:1", status="created", match_rule="manual")
    pg_session.add(link)
    pg_session.flush()
    entity = CanonicalEntity(sport="nba", entity_type="player", display_name="Vendor name",
                             created_by_link_id=link.id)
    pg_session.add(entity)
    pg_session.commit()
    # This plan tests the CAST concatenation path. Full purge trigger port is plan06.
    _purge_links(pg_session.connection())
    pg_session.commit()
    pg_session.refresh(entity)
    assert entity.display_name == f"Purged Sportradar entity {entity.id}"


def test_llm_advice_is_clipped(pg_session):
    values = dict(game_id="pg_advice", sport="nba", prediction_type="winner", pick="home",
                  expires_at=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=1))
    row = LLMAdviceCache(**values, advice=clip("x" * 5000, COLUMN_LIMITS["llm_advice_cache.advice"]))
    pg_session.add(row)
    pg_session.commit()
    pg_session.refresh(row)
    assert len(row.advice) == 2000
    with pytest.raises(DataError):
        with pg_session.begin_nested():
            pg_session.add(LLMAdviceCache(**values, advice="x" * 5000))
            pg_session.flush()


@pytest.mark.asyncio
async def test_last_error_capped_at_500(pg_session, pg_db_engine, monkeypatch):
    from sqlalchemy.orm import sessionmaker
    from src.jobs import registry, runner
    monkeypatch.setattr(settings, "provider_error_max_chars", 5000)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    class Failing:
        provider = "pg_portability"
        job_type = "pg_failure"
        async def fetch(self, ctx):
            raise ValueError("x" * 5000)
        def apply(self, ctx, db, unit):
            raise AssertionError("unreachable")
    registry.register_handler(Failing())
    row = ProviderJob(provider="pg_portability", job_type="pg_failure", partition_key="p",
        status="running", attempts=1, run_after=now, lease_owner="owner", lease_expires_at=now + timedelta(minutes=5))
    pg_session.add(row)
    pg_session.commit()
    result = await runner.run_job(sessionmaker(bind=pg_db_engine), row.id, "owner", now_fn=lambda: now)
    assert result == "failed"
    pg_session.refresh(row)
    assert len(row.last_error) == 500
    assert len(pg_session.get(ProviderHealth, ("pg_portability", "pg_failure")).last_error) == 200
    assert len(pg_session.query(ProviderHealthEvent).one().error) == 200


def test_health_errors_redacted_before_column_clipping(pg_session, monkeypatch):
    from src.jobs.health import record_failure
    monkeypatch.setattr(settings, "provider_error_max_chars", 5000)
    monkeypatch.setattr(settings, "odds_api_key", "synthetic-portability-secret")
    record_failure(pg_session, "pg_health", "failure", "apiKey=synthetic-portability-secret " + "x" * 5000)
    pg_session.commit()
    health = pg_session.get(ProviderHealth, ("pg_health", "failure"))
    assert len(health.last_error) == 200
    assert "synthetic-portability-secret" not in health.last_error
    assert len(pg_session.query(ProviderHealthEvent).one().error) == 200


def test_db_url_default_has_no_password():
    url = make_url(Settings.model_fields["database_url"].default)
    assert url.get_backend_name() == "postgresql"
    assert url.password is None
