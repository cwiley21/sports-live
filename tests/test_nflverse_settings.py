"""Phase 12 nflverse settings defaults."""

import os
from pathlib import Path

from src.config.settings import Settings


def _settings() -> Settings:
    return Settings(_env_file=None)


def test_nflverse_enabled_default_false(monkeypatch):
    monkeypatch.delenv("NFLVERSE_ENABLED", raising=False)
    assert _settings().nflverse_enabled is False


def test_data_dir_outside_repo_and_onedrive(monkeypatch):
    monkeypatch.delenv("NFLVERSE_DATA_DIR", raising=False)
    value = _settings().nflverse_data_dir
    assert value.endswith("nfl-live" + os.sep + "nflverse")
    repo = Path(__file__).resolve().parents[1]
    resolved = Path(value).resolve()
    assert repo not in resolved.parents
    assert "onedrive" not in value.lower() or os.environ.get("LOCALAPPDATA", "").lower() in value.lower()


def test_threshold_defaults(monkeypatch):
    for name in ("NFLVERSE_STALE_AFTER_DAYS", "NFLVERSE_UNAPPLIED_DIGEST_HOURS", "NFLVERSE_UNIT_ROWS"):
        monkeypatch.delenv(name, raising=False)
    s = _settings()
    assert s.nflverse_stale_after_days == 4
    assert s.nflverse_unapplied_digest_hours == 48
    assert s.nflverse_unit_rows == 12000
    assert s.nflverse_first_season == 2016


def test_size_caps(monkeypatch):
    monkeypatch.delenv("NFLVERSE_MAX_DOWNLOAD_BYTES", raising=False)
    monkeypatch.delenv("NFLVERSE_MAX_DECOMPRESSED_BYTES", raising=False)
    s = _settings()
    assert s.nflverse_max_download_bytes == 100_000_000
    assert s.nflverse_max_decompressed_bytes == 800_000_000


def test_participation_enabled_default_false_and_env(monkeypatch):
    monkeypatch.delenv("NFLVERSE_PARTICIPATION_ENABLED", raising=False)
    assert _settings().nflverse_participation_enabled is False
    monkeypatch.setenv("NFLVERSE_PARTICIPATION_ENABLED", "true")
    assert _settings().nflverse_participation_enabled is True
