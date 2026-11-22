"""URL guard regression checks without opening a database."""
import pytest

from src.ingest.backfill import DbLocationError, check_db_location


def test_postgres_database_name_is_not_a_local_path(tmp_path, monkeypatch):
    synced = tmp_path / "OneDrive - X"
    synced.mkdir()
    monkeypatch.chdir(synced)
    assert check_db_location("postgresql+psycopg2://u:p@127.0.0.1:5432/nfl_live") is None


def test_sqlite_onedrive_refused(tmp_path):
    with pytest.raises(DbLocationError):
        check_db_location(f"sqlite:///{tmp_path / 'OneDrive - X' / 'test.db'}")


def test_sqlite_onedrive_explicit_override(tmp_path):
    path = tmp_path / "OneDrive - X" / "test.db"
    assert check_db_location(f"sqlite:///{path}", allow=True) == str(path.resolve())


@pytest.mark.parametrize("url", ["sqlite://", "sqlite:///:memory:"])
def test_memory_database_has_no_path(url):
    assert check_db_location(url) is None
