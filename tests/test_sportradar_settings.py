"""Phase 13 Sportradar settings defaults and validators."""

import datetime
import os

import pytest
from pydantic import ValidationError

from src.config.settings import Settings

FAKE_KEY = "FAKE-SECRET-0123456789abcdef"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in list(os.environ):
        if name.upper().startswith("SPORTRADAR_"):
            monkeypatch.delenv(name, raising=False)


def _s() -> Settings:
    return Settings(_env_file=None)


def test_defaults():
    s = _s()
    assert s.sportradar_enabled is False
    assert s.sportradar_api_key is None
    assert s.sportradar_access_level == "trial"
    assert s.sportradar_base_url == "https://api.sportradar.com/nba"
    assert s.sportradar_daily_call_cap == 30
    assert s.sportradar_min_interval_seconds == 2.0
    assert s.sportradar_trial_ends_on is None


def test_trial_end_date_parses(monkeypatch):
    monkeypatch.setenv("SPORTRADAR_TRIAL_ENDS_ON", "2026-12-01")
    assert _s().sportradar_trial_ends_on == datetime.date(2026, 12, 1)


def test_blank_values_become_none(monkeypatch):
    monkeypatch.setenv("SPORTRADAR_TRIAL_ENDS_ON", "")
    monkeypatch.setenv("SPORTRADAR_API_KEY", "  ")
    s = _s()
    assert s.sportradar_trial_ends_on is None
    assert s.sportradar_api_key is None


def test_key_is_read(monkeypatch):
    monkeypatch.setenv("SPORTRADAR_API_KEY", FAKE_KEY)
    assert _s().sportradar_api_key == FAKE_KEY


@pytest.mark.parametrize("level", ["trial", "production"])
def test_access_level_ok(monkeypatch, level):
    monkeypatch.setenv("SPORTRADAR_ACCESS_LEVEL", level)
    assert _s().sportradar_access_level == level


def test_access_level_rejected(monkeypatch):
    monkeypatch.setenv("SPORTRADAR_ACCESS_LEVEL", "sandbox")
    with pytest.raises(ValidationError):
        _s()


@pytest.mark.parametrize(
    "url",
    [
        "http://api.sportradar.com/nba",
        "https://evil.example/nba",
        "https://user:pw@api.sportradar.com/nba",
        "https://api.sportradar.com/nba?api_key=x",
        "https://api.sportradar.com.evil.example/nba",
        "https://api.sportradar.com:8443/nba",
        "https://api.sportradar.com/nba#frag",
    ],
)
def test_base_url_rejected(monkeypatch, url):
    monkeypatch.setenv("SPORTRADAR_BASE_URL", url)
    with pytest.raises(ValidationError):
        _s()


def test_base_url_trailing_slash_stripped(monkeypatch):
    monkeypatch.setenv("SPORTRADAR_BASE_URL", "https://api.sportradar.com/nba/")
    assert _s().sportradar_base_url == "https://api.sportradar.com/nba"


@pytest.mark.parametrize("cap", ["0", "1001", "-5", "true", "abc"])
def test_cap_rejected(monkeypatch, cap):
    monkeypatch.setenv("SPORTRADAR_DAILY_CALL_CAP", cap)
    with pytest.raises(ValidationError):
        _s()


@pytest.mark.parametrize("cap", ["1", "1000"])
def test_cap_bounds_ok(monkeypatch, cap):
    monkeypatch.setenv("SPORTRADAR_DAILY_CALL_CAP", cap)
    assert _s().sportradar_daily_call_cap == int(cap)


@pytest.mark.parametrize("interval", ["0.5", "0.99", "abc"])
def test_interval_rejected(monkeypatch, interval):
    monkeypatch.setenv("SPORTRADAR_MIN_INTERVAL_SECONDS", interval)
    with pytest.raises(ValidationError):
        _s()


def test_interval_one_ok(monkeypatch):
    monkeypatch.setenv("SPORTRADAR_MIN_INTERVAL_SECONDS", "1.0")
    assert _s().sportradar_min_interval_seconds == 1.0


def test_validation_errors_do_not_echo_key(monkeypatch):
    monkeypatch.setenv("SPORTRADAR_API_KEY", FAKE_KEY)
    monkeypatch.setenv("SPORTRADAR_DAILY_CALL_CAP", "0")
    with pytest.raises(ValidationError) as info:
        _s()
    assert FAKE_KEY not in str(info.value)
