"""Synthetic SQLite -> scratch PostgreSQL tests for src.core.pg_copy.

The "old database" here is a throwaway SQLite file built with create_all; targets are
disposable nfl_live_test_* PostgreSQL databases (guarded by tests/_pgadmin.py). Nothing
touches the live SQLite file or the live DATABASE_URL.
"""
from contextlib import contextmanager
from datetime import date, datetime
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile

import pytest
from sqlalchemy import create_engine, insert, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from src.core import pg_copy
from src.core.db_engine import create_db_engine
from src.core.migrations import upgrade_to_head
from src.models import Base, User
from tests import _pgadmin as pg

EMAILS = ["alice-secret@example.com", "bob-secret@example.com",
          "carol-secret@example.com", "dave-secret@example.com"]
BIG_ID = 2_000_000


def _seed(path: Path) -> None:
    """Build the fake old database: small but type-diverse."""
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    clones = pg_copy.table_clones()  # none_as_null clones: None means SQL NULL
    t = lambda name: clones[name]  # noqa: E731
    stamp = datetime(2025, 9, 7, 13, 5, 9, 123456)
    with engine.begin() as c:
        c.execute(insert(t("users")), [
            dict(id=1, username="alice", email=EMAILS[0], email_verified=True, oauth_provider="google",
                 oauth_id="g-1", display_name="Alice", avatar_url=None, is_active=True,
                 created_at=stamp, updated_at=stamp),
            dict(id=2, username="bob", email=EMAILS[1], email_verified=False, oauth_provider=None,
                 oauth_id=None, display_name="Bob", avatar_url=None, is_active=False,
                 created_at=stamp, updated_at=stamp),
            dict(id=3, username="carol", email=EMAILS[2], email_verified=None, oauth_provider="discord",
                 oauth_id="d-3", display_name="Carol", avatar_url=None, is_active=None,
                 created_at=stamp, updated_at=stamp),
            dict(id=BIG_ID, username="dave", email=EMAILS[3], email_verified=None, oauth_provider=None,
                 oauth_id=None, display_name="Dave", avatar_url=None, is_active=True,
                 created_at=stamp, updated_at=stamp),
        ])
        c.execute(insert(t("user_identities")), [
            dict(id=1, user_id=1, provider="google", provider_user_id="g-1", created_at=stamp)])
        c.execute(insert(t("auth_sessions")), [
            dict(id="s" * 32, user_id=1, created_at=stamp, last_reissued_at=stamp, revoked_at=None,
                 user_agent="pytest")])
        c.execute(insert(t("predictions")), [
            dict(id=i, game_id=f"g{i}", game_name=f"A @ B {i}", prediction_type="spread", pick="A",
                 confidence=0.1 * (i % 10), wager_amount=100.0, is_locked=bool(i % 2),
                 is_correct=None if i % 3 else True, game_start_time=stamp, created_at=stamp,
                 updated_at=stamp, points_awarded=i)
            for i in range(1, 26)] + [
            dict(id=BIG_ID, game_id="gbig", game_name="Big", prediction_type="moneyline", pick="B",
                 confidence=0.5, wager_amount=1.5, is_locked=False, is_correct=False,
                 game_start_time=None, created_at=stamp, updated_at=stamp, points_awarded=0)])
        c.execute(insert(t("user_predictions")), [dict(user_id=1, prediction_id=1),
                                                  dict(user_id=2, prediction_id=2)])
        c.execute(insert(t("betting_bankroll")), [
            dict(id=1, user_id=1, sport="all", week=1, season=2025, created_at=stamp, updated_at=stamp),
            dict(id=2, user_id=3, sport="nfl", week=1, season=2025, created_at=stamp, updated_at=stamp)])
        c.execute(insert(t("players")), [
            dict(id=1, espn_id="p1", sport="nfl", name="Pat", birth_date=date(1999, 2, 3), height_in=75.5,
                 updated_at=stamp)])
        c.execute(insert(t("games")), [
            dict(id=g, espn_id=f"e{g}", sport="nfl", season=2025, season_type=2, week=g, game_date=stamp,
                 completed=bool(g % 2)) for g in (1, 2, 3)])
        c.execute(insert(t("player_game_stats")), [
            dict(id=1, player_id=1, game_id=1, sport="nfl", starter=True, did_not_play=False,
                 raw_json={"a": [1, 2, {"b": None}], "z": 1.5}),
            dict(id=2, player_id=1, game_id=2, sport="mlb", starter=None, did_not_play=True,
                 raw_json=[1, "two", None]),
            dict(id=3, player_id=1, game_id=3, sport="x", starter=False, did_not_play=None, raw_json=None)])
        c.execute(insert(t("nflverse_plays")), [
            dict(game_id="2020_01_A_B", play_id=1, season=2020, season_type="REG", shotgun=None),
            dict(game_id="2021_01_A_B", play_id=1, season=2021, season_type="REG", shotgun=1)])
        c.execute(insert(t("nflverse_assets")), [
            dict(dataset="pbp", partition="2020", sha256="a" * 64, state="active"),
            dict(dataset="pbp", partition="2021", sha256="b" * 64, state="active")])
    engine.dispose()


@pytest.fixture(scope="module")
def source_db(tmp_path_factory):
    path = tmp_path_factory.mktemp("pgcopy-src") / "old.db"
    _seed(path)
    return path


@contextmanager
def _scratch():
    name = pg.create_test_database()
    url = pg.test_database_url(name)
    engine = create_db_engine(url)
    try:
        upgrade_to_head(url)
        yield engine, url
    finally:
        engine.dispose()
        pg.drop_test_database(name)


@pytest.fixture
def target():
    with _scratch() as (engine, url):
        engine.test_url = url
        yield engine


@pytest.fixture
def source(source_db):
    engine = pg_copy.open_source(source_db)
    yield engine
    engine.dispose()


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _scalar(engine, sql, **params):
    with engine.connect() as c:
        return c.execute(text(sql), params).scalar_one()


def test_copy_converts_types(source, target):
    result = pg_copy.copy_all(source, target)
    assert result["total_rows"] > 40
    users = Base.metadata.tables["users"]
    with target.connect() as c:
        rows = {r.username: r for r in c.execute(select(users))}
    assert rows["alice"].is_active is True and rows["bob"].is_active is False
    assert rows["carol"].is_active is None
    assert rows["alice"].created_at == datetime(2025, 9, 7, 13, 5, 9, 123456)
    assert pg_copy.verify(source, target)["ok"]
    assert _scalar(target, "SELECT birth_date FROM players WHERE id = 1") == date(1999, 2, 3)
    pgs = Base.metadata.tables["player_game_stats"]
    with target.connect() as c:
        raw = {r.id: r.raw_json for r in c.execute(select(pgs.c.id, pgs.c.raw_json))}
    assert raw[1] == {"a": [1, 2, {"b": None}], "z": 1.5}
    assert raw[2] == [1, "two", None]
    # The none_as_null trap: SQL NULL must stay SQL NULL, not become the JSON value null.
    assert _scalar(target, "SELECT count(*) FROM player_game_stats WHERE raw_json IS NULL") == 1
    assert _scalar(target, "SELECT count(*) FROM player_game_stats WHERE raw_json::text = 'null'") == 0
    assert _scalar(target, "SELECT is_active FROM users WHERE id = 3") is None
    assert _scalar(target, "SELECT pg_typeof(is_active)::text FROM users LIMIT 1") == "boolean"


def test_row_counts_and_hashes_match(source, target):
    pg_copy.copy_all(source, target)
    result = pg_copy.verify(source, target)
    assert result["ok"] and not result["mismatches"]
    assert all(t["match"] and t["source"] == t["target"] for t in result["tables"].values())
    assert result["tables"]["predictions"]["source"] == 26
    assert all(s["ok"] for s in result["spot"].values())


def test_sequences_reset(source, target):
    pg_copy.copy_all(source, target)
    with Session(target) as session:
        user = User(username="erin", email="erin@example.com")
        session.add(user)
        session.commit()
        assert user.id > BIG_ID
    seqs = pg_copy.verify(source, target)["sequences"]
    assert seqs["users"]["ok"] and seqs["predictions"]["ok"]
    # An empty table keeps its next value at 1 (setval with is_called false).
    assert seqs["role_audit"]["ok"] and seqs["role_audit"]["max_id"] is None
    assert seqs["role_audit"]["is_called"] is False and seqs["role_audit"]["last_value"] == 1


def test_rerun_with_replace_is_idempotent(source, target):
    name = target.url.database
    pg_copy.copy_all(source, target, replace=True, confirm_replace=name)
    first = pg_copy.verify(source, target)
    pg_copy.copy_all(source, target, replace=True, confirm_replace=name)
    second = pg_copy.verify(source, target)
    assert first["ok"] and second["ok"]
    assert {n: t["target_sha256"] for n, t in first["tables"].items()} == \
           {n: t["target_sha256"] for n, t in second["tables"].items()}


@pytest.mark.parametrize("confirm", [None, "", "nfl_live", "some_other_db"])
def test_replace_refused_without_matching_confirmation(source, target, confirm):
    """--replace TRUNCATEs every table, so it must name the target database (WR-04)."""
    pg_copy.copy_all(source, target)
    before = _scalar(target, "SELECT count(*) FROM users")
    with pytest.raises(pg_copy.ReplaceNotConfirmed):
        pg_copy.copy_all(source, target, replace=True, confirm_replace=confirm)
    assert _scalar(target, "SELECT count(*) FROM users") == before == len(EMAILS)


def test_cli_replace_requires_confirm_flag(source_db, target, tmp_path):
    url_text = target.test_url.render_as_string(hide_password=False)
    base = ["copy", "--source", str(source_db), "--target", url_text, "--replace",
            "--report", str(tmp_path / "r.json")]
    assert pg_copy.main(base) == pg_copy.EXIT_OTHER  # flag missing: nothing is touched
    assert _scalar(target, "SELECT count(*) FROM users") == 0
    assert pg_copy.main(base + ["--confirm-replace", "wrong_db"]) == pg_copy.EXIT_OTHER
    assert _scalar(target, "SELECT count(*) FROM users") == 0
    assert pg_copy.main(base + ["--confirm-replace", target.url.database]) == pg_copy.EXIT_OK
    assert _scalar(target, "SELECT count(*) FROM users") == len(EMAILS)


def test_refuses_nonempty_target_without_replace(source, target):
    pg_copy.copy_all(source, target)
    with pytest.raises(pg_copy.TargetNotEmpty):
        pg_copy.copy_all(source, target)
    report = pg_copy.preflight(source, target, replace=False)
    assert not report["ok"] and any("not empty" in e for e in report["errors"])
    assert pg_copy.preflight(source, target, replace=True)["ok"]


def test_copy_is_all_or_nothing(source, target, monkeypatch):
    calls = []
    real = pg_copy.insert

    def flaky(table, *a, **kw):
        calls.append(table.name)
        if len(calls) == 3:
            raise RuntimeError("boom")
        return real(table, *a, **kw)

    monkeypatch.setattr(pg_copy, "insert", flaky)
    with pytest.raises(RuntimeError, match="boom"):
        pg_copy.copy_all(source, target)
    assert len(calls) == 3
    for name in pg_copy.table_clones():
        assert _scalar(target, f'SELECT count(*) FROM "{name}"') == 0, name


def test_verify_detects_mismatch(source, target, source_db, tmp_path, capsys):
    pg_copy.copy_all(source, target)
    with target.begin() as c:
        c.execute(text("UPDATE predictions SET pick = 'ZZZ' WHERE id = 7"))
    result = pg_copy.verify(source, target)
    assert not result["ok"]
    first = result["mismatches"][0]
    assert first["table"] == "predictions" and first["column"] == "pick" and first["pk"] == "7"
    assert not result["tables"]["predictions"]["match"]
    url = target.test_url.render_as_string(hide_password=False)
    code = pg_copy.main(["verify", "--source", str(source_db), "--target", url,
                         "--report", str(tmp_path / "r.json")])
    assert code == 3
    assert "MISMATCH" in capsys.readouterr().err


def test_preflight_flags_nul_and_int32(source_db, target, tmp_path):
    bad = tmp_path / "bad.db"
    shutil.copy(source_db, bad)
    with sqlite3.connect(bad) as raw:
        raw.execute("UPDATE users SET display_name = 'a' || char(0) || 'b' WHERE id = 1")
        raw.execute("UPDATE predictions SET points_awarded = 3000000000 WHERE id = 2")
    report = pg_copy.preflight(bad, target)
    assert not report["ok"]
    joined = "\n".join(report["errors"])
    assert "users.display_name" in joined and "NUL" in joined
    assert "predictions.points_awarded" in joined and "pk=2" in joined


def test_preflight_reports_repairs(source, target):
    report = pg_copy.preflight(source, target)
    assert report["ok"], report["errors"]
    repairs = report["repairs"]
    assert repairs["status"] == "repairs_needed"
    assert repairs["identities_missing"] == 1  # carol; alice already has her identity
    assert repairs["bankroll_legacy_rows"] == 1
    assert repairs["nflverse_stale"]["pbp"] == {"seasons": ["2020"], "assets_to_requeue": 1}
    assert any(w.startswith("repairs_needed") for w in report["warnings"])
    pg_copy.copy_all(source, target)
    applied = pg_copy.apply_repairs(target, now=datetime(2026, 1, 2, 3, 4, 5))
    assert applied["identities_inserted"] == 1 and applied["bankroll_deleted"] == 1
    assert applied["nflverse_assets_requeued"] == {"pbp": 1, "stats": 0}
    assert _scalar(target, "SELECT count(*) FROM user_identities WHERE provider = 'discord'") == 1
    assert _scalar(target, "SELECT sha256 IS NULL FROM nflverse_assets WHERE partition = '2020'")
    assert _scalar(target, "SELECT upstream_seen_at FROM nflverse_assets WHERE partition = '2020'") \
        == datetime(2026, 1, 2, 3, 4, 5)
    assert _scalar(target, "SELECT sha256 IS NOT NULL FROM nflverse_assets WHERE partition = '2021'")
    assert pg_copy.apply_repairs(target) == {"identities_inserted": 0, "bankroll_deleted": 0,
                                             "nflverse_assets_requeued": {"pbp": 0, "stats": 0}}


def test_source_is_never_modified(source_db, source, target, tmp_path):
    before = (_sha(source_db), source_db.stat().st_mtime_ns)
    pg_copy.preflight(source, target)
    pg_copy.copy_all(source, target)
    pg_copy.verify(source, target)
    assert (_sha(source_db), source_db.stat().st_mtime_ns) == before
    with pytest.raises(OperationalError):
        with source.begin() as c:
            c.execute(text("INSERT INTO users (id, username, email) VALUES (99, 'x', 'x@example.com')"))
    with pytest.raises(OperationalError):
        with source.begin() as c:
            c.execute(text("DELETE FROM users"))
    assert (_sha(source_db), source_db.stat().st_mtime_ns) == before


def test_table_name_guard():
    assert pg_copy.quote("users") == "users"
    with pytest.raises(ValueError):
        pg_copy.quote("users; DROP TABLE users")
    with pytest.raises(ValueError):
        pg_copy.quote('"users"')


def test_report_has_no_password_or_pii(source_db, target, tmp_path, capsys):
    url = target.test_url
    password = url.password
    assert password
    url_text = url.render_as_string(hide_password=False)
    copy_report, verify_report = tmp_path / "copy.json", tmp_path / "verify.json"
    assert pg_copy.main(["copy", "--source", str(source_db), "--target", url_text,
                         "--report", str(copy_report)]) == 0
    with target.begin() as c:
        c.execute(text("UPDATE users SET email = 'tampered-secret@example.org' WHERE id = 1"))
    assert pg_copy.main(["verify", "--source", str(source_db), "--target", url_text,
                         "--report", str(verify_report)]) == 3
    out = capsys.readouterr()
    everything = out.out + out.err + copy_report.read_text() + verify_report.read_text()
    assert password not in everything
    for email in EMAILS + ["tampered-secret@example.org"]:
        assert email not in everything
    mismatch = json.loads(verify_report.read_text())["verify"]["mismatches"][0]
    assert mismatch["table"] == "users" and mismatch["column"] == "email"
    assert mismatch["source_value_repr"] == "<redacted>"
    assert "s" * 32 not in everything  # session ids are secrets too


def test_user_identities_values_are_redacted_in_reports(source_db, target, tmp_path, capsys):
    """user_identities.provider_user_id is the OAuth subject id (same as users.oauth_id)."""
    assert "user_identities" in pg_copy.PII_VALUE_TABLES
    url_text = target.test_url.render_as_string(hide_password=False)
    assert pg_copy.main(["copy", "--source", str(source_db), "--target", url_text,
                         "--report", str(tmp_path / "copy.json")]) == 0
    with target.begin() as c:
        c.execute(text("UPDATE user_identities SET provider_user_id = 'tampered-subject-id' "
                       "WHERE id = 1"))
    report_path = tmp_path / "verify.json"
    assert pg_copy.main(["verify", "--source", str(source_db), "--target", url_text,
                         "--report", str(report_path)]) == 3
    out = capsys.readouterr()
    everything = out.out + out.err + report_path.read_text()
    mismatch = json.loads(report_path.read_text())["verify"]["mismatches"][0]
    assert mismatch["table"] == "user_identities" and mismatch["column"] == "provider_user_id"
    assert mismatch["source_value_repr"] == mismatch["target_value_repr"] == "<redacted>"
    assert "tampered-subject-id" not in everything and "g-1" not in everything


def test_main_rejects_non_postgres_target(source_db, tmp_path):
    assert pg_copy.main(["preflight", "--source", str(source_db), "--target", "sqlite:///x.db",
                         "--report", str(tmp_path / "r.json")]) == 4


def test_backup_subcommand(source_db, capsys):
    dest_dir = Path(tempfile.mkdtemp(prefix="pgcopy-backup-"))
    try:
        if "onedrive" in str(dest_dir).lower():
            pytest.skip("temp directory is inside OneDrive; backup_database refuses such destinations")
        assert pg_copy.main(["backup", "--source", str(source_db), "--dest-dir", str(dest_dir)]) == 0
        produced = list(dest_dir.glob("nfl-live.pre-postgres-*.db"))
        assert len(produced) == 1
        with sqlite3.connect(produced[0]) as copy, sqlite3.connect(source_db) as orig:
            for table in ("users", "predictions", "games", "nflverse_plays", "nflverse_assets"):
                q = f'SELECT COUNT(*) FROM "{table}"'
                assert copy.execute(q).fetchone() == orig.execute(q).fetchone()
            assert copy.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    finally:
        shutil.rmtree(dest_dir, ignore_errors=True)


def test_integer_storage_in_float_column_verifies(source_db, target, tmp_path):
    """Plan 12 rehearsal bug: INTEGER-affinity storage of a Float model column ("100" vs "100.0")."""
    path = tmp_path / "int-affinity.db"
    shutil.copyfile(source_db, path)
    raw = sqlite3.connect(path)
    raw.execute("PRAGMA writable_schema = ON")
    raw.execute("UPDATE sqlite_master SET sql = replace(sql, 'wager_amount FLOAT', 'wager_amount INTEGER') "
                "WHERE type = 'table' AND name = 'predictions'")
    raw.commit()
    raw.close()
    raw = sqlite3.connect(path)  # reopen so the edited schema is read
    for pid, amount in ((1, 100), (2, 1000), (3, 50)):
        raw.execute("UPDATE predictions SET wager_amount = ? WHERE id = ?", (amount, pid))
    raw.commit()
    kinds = {r[0]: r[1] for r in raw.execute("SELECT id, typeof(wager_amount) FROM predictions WHERE id <= 3")}
    raw.close()
    assert kinds == {1: "integer", 2: "integer", 3: "integer"}  # the fixture really stores integers

    src = pg_copy.open_source(path)
    try:
        pg_copy.copy_all(src, target)
        report = pg_copy.verify(src, target)
    finally:
        src.dispose()
    assert report["ok"], report["mismatches"]
    assert report["tables"]["predictions"]["match"]
    with target.connect() as c:
        rows = c.execute(text("SELECT id, wager_amount FROM predictions WHERE id <= 3 ORDER BY id")).all()
    assert rows == [(1, 100.0), (2, 1000.0), (3, 50.0)]
    assert all(isinstance(r[1], float) for r in rows)
