"""SQL echo logs bound parameters (session ids, emails), so it is opt-in via SQL_ECHO only."""
from src.config.settings import Settings


def test_sql_echo_defaults_off_even_when_debug_is_on(monkeypatch):
    monkeypatch.delenv("SQL_ECHO", raising=False)
    monkeypatch.delenv("DEBUG", raising=False)
    s = Settings(_env_file=None)
    assert s.debug is True
    assert s.sql_echo is False


def test_sql_echo_is_its_own_switch(monkeypatch):
    monkeypatch.setenv("SQL_ECHO", "true")
    monkeypatch.setenv("DEBUG", "false")
    s = Settings(_env_file=None)
    assert s.sql_echo is True and s.debug is False


def test_application_engine_does_not_echo_by_default():
    from src.core import database
    from src.config import settings
    assert database.engine.echo is bool(settings.sql_echo)
