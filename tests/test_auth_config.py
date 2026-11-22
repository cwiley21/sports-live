"""Startup validation of auth configuration, tested on fresh Settings objects."""
import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import main
from src.config import settings as live_settings
from src.config.settings import DEFAULT_JWT_SECRET, Settings
from src.core import session_cookie

STRONG = "x" * 48
ENV_EXAMPLE = Path(__file__).resolve().parent.parent / ".env.example"


def _settings(env_file=None, **kw) -> Settings:
    """Isolated from the developer's .env; conftest's AUTH_DEV_BYPASS=true is overridden."""
    kw.setdefault("auth_dev_bypass", False)
    return Settings(_env_file=env_file, **kw)


@pytest.mark.parametrize("environment", ["production", "staging"])
@pytest.mark.parametrize("secret", ["", "   ", "short", "x" * 31, DEFAULT_JWT_SECRET])
def test_weak_jwt_secret_fails_outside_development(environment, secret):
    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY must be a random value"):
        _settings(environment=environment, jwt_secret_key=secret).validate_auth_config()


def test_error_never_contains_the_secret():
    with pytest.raises(RuntimeError) as e:
        _settings(environment="production", jwt_secret_key="sekret-value").validate_auth_config()
    assert "sekret-value" not in str(e.value)


def test_weak_session_secret_fails_when_set():
    s = _settings(environment="production", jwt_secret_key=STRONG, session_secret_key="short")
    with pytest.raises(RuntimeError, match="SESSION_SECRET_KEY must be a random value"):
        s.validate_auth_config()


def test_blank_session_secret_falls_back_to_the_checked_jwt_secret():
    s = _settings(environment="production", jwt_secret_key=STRONG, session_secret_key="",
                  frontend_url="https://app.example.com", cors_origins=["https://app.example.com"])
    s.validate_auth_config()
    assert s.get_session_secret() == STRONG


@pytest.mark.parametrize("secret", ["", DEFAULT_JWT_SECRET, "short"])
def test_development_only_warns_about_a_weak_secret(secret, caplog):
    with caplog.at_level(logging.WARNING):
        _settings(environment="development", jwt_secret_key=secret).validate_auth_config()
    assert "JWT_SECRET_KEY" in caplog.text


def test_shipped_env_example_starts_in_development_and_fails_clearly_in_production():
    _settings(env_file=ENV_EXAMPLE, environment="development").validate_auth_config()
    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY must be a random value"):
        _settings(env_file=ENV_EXAMPLE, environment="production").validate_auth_config()


@pytest.mark.parametrize("value,expected", [("Production", "production"), (" STAGING ", "staging"),
                                            ("development", "development")])
def test_environment_is_normalized(value, expected):
    assert _settings(environment=value).environment == expected


@pytest.mark.parametrize("value", ["prod", "dev", "", "test"])
def test_unknown_environment_is_refused(value):
    with pytest.raises(ValidationError, match="environment"):
        _settings(environment=value)


APP = "https://app.example.com"


def _deployed(environment="production", **kw) -> Settings:
    kw.setdefault("frontend_url", APP)
    kw.setdefault("cors_origins", [APP])
    return _settings(environment=environment, jwt_secret_key=STRONG, **kw)


@pytest.mark.parametrize("environment", ["production", "staging"])
def test_correct_deployed_config_passes(environment):
    _deployed(environment).validate_auth_config()


def test_frontend_url_trailing_slash_is_tolerated():
    _deployed(frontend_url=APP + "/").validate_auth_config()


@pytest.mark.parametrize("environment", ["production", "staging"])
def test_wildcard_origin_is_refused(environment):
    with pytest.raises(RuntimeError, match=r'must not contain "\*"'):
        _deployed(environment, cors_origins=["*", APP]).validate_auth_config()


@pytest.mark.parametrize("local", ["http://localhost:5173", "http://127.0.0.1:5173", "http://[::1]:5173"])
def test_localhost_origin_is_refused_outside_development(local):
    with pytest.raises(RuntimeError, match="must not include localhost"):
        _deployed(cors_origins=[APP, local]).validate_auth_config()


def test_default_origins_are_refused_outside_development():
    """A deployment from the template that never set CORS_ORIGINS."""
    with pytest.raises(RuntimeError, match="must not include localhost"):
        _settings(environment="production", jwt_secret_key=STRONG, frontend_url=APP).validate_auth_config()


def test_frontend_url_missing_from_origins_is_refused():
    with pytest.raises(RuntimeError, match="FRONTEND_URL"):
        _deployed(frontend_url="https://other.example.com").validate_auth_config()


def test_development_ignores_cors_origins_and_keeps_the_local_frontend():
    s = _settings(environment="development", cors_origins=["*"])
    s.validate_auth_config()
    assert "*" not in s.get_cors_origins()
    assert "http://localhost:5173" in s.get_cors_origins()


@pytest.mark.parametrize("environment,secure", [("development", False), ("staging", True), ("production", True)])
def test_cookie_secure_everywhere_except_development(monkeypatch, environment, secure):
    monkeypatch.setattr(live_settings, "environment", environment)
    assert session_cookie._secure() is secure


def test_auth_cookie_in_development_is_not_secure_so_local_http_keeps_working():
    r = TestClient(main.app).post("/auth/logout")
    assert all("Secure" not in c for c in r.headers.get_list("set-cookie"))
