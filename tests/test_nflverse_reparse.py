import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import func, select, update

from src.models import NflverseAsset, NflversePlay
from src.nflverse.reparse import reset_digests
from tests.test_nflverse_jobs import db_count, drain, enqueue, env, import_base  # noqa: F401

_spec = importlib.util.spec_from_file_location(
    "nflverse_backfill", Path(__file__).resolve().parents[1] / "scripts" / "nflverse_backfill.py")
backfill = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(backfill)


def _seed(db):
    for ds, part in (("pbp", "2024"), ("pbp", "2025"), ("ftn", "2025"), ("participation", "2025"), ("stats", "2025")):
        db.add(NflverseAsset(dataset=ds, partition=part, generation=1, state="active", sha256="abc"))
    db.commit()


def _shas(db):
    return {(a.dataset, a.partition): a.sha256 for a in db.scalars(select(NflverseAsset))}


def test_reset_defaults_to_pbp_ftn_only(env):
    with env() as db:
        _seed(db)
        assert reset_digests(db) == 3
        db.commit()
        shas = _shas(db)
    assert shas[("pbp", "2025")] is None and shas[("ftn", "2025")] is None
    assert shas[("participation", "2025")] == "abc" and shas[("stats", "2025")] == "abc"
    with env() as db:
        assert {a.state for a in db.scalars(select(NflverseAsset))} == {"active"}


def test_reset_filters_seasons(env):
    with env() as db:
        _seed(db)
        assert reset_digests(db, ("pbp",), [2024]) == 1
        db.commit()
        shas = _shas(db)
    assert shas[("pbp", "2024")] is None and shas[("pbp", "2025")] == "abc"


def test_reset_unknown_dataset(env):
    with env() as db:
        with pytest.raises(ValueError):
            reset_digests(db, ("bogus",))


def test_reimport_after_reset_fills_new_columns(env):
    import_base(env)
    with env() as db:
        assert db.scalar(select(func.count()).select_from(NflversePlay).where(
            NflversePlay.pass_location.is_not(None))) > 0
        db.execute(update(NflversePlay).values(pass_location=None, run_gap=None))
        db.commit()
        assert reset_digests(db, ("pbp",)) >= 1
        db.commit()
    enqueue(env, "nflverse_pbp", "pbp:2025")
    drain(env)
    with env() as db:
        assert db.scalar(select(func.count()).select_from(NflversePlay).where(
            NflversePlay.pass_location.is_not(None))) > 0
        assert db.get(NflverseAsset, ("pbp", "2025")).state == "active"


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "LOCALHOST", "::1"])
def test_guard_allows_local(host):
    shown = f"[{host}]" if ":" in host else host
    assert backfill.guard_database(f"postgresql+psycopg2://u:p@{shown}:5432/nfl_live").lower() == host.lower()


def test_guard_allows_sqlite():
    backfill.guard_database("sqlite:///x.db")


@pytest.mark.parametrize("host", ["db.example.com", "10.0.0.5"])
def test_guard_refuses_remote(host, capsys):
    with pytest.raises(SystemExit) as exc:
        backfill.guard_database("postgresql+psycopg2://u:" + "secretpw" + f"@{host}:5432/nfl_live")
    assert exc.value.code == 2
    assert "secretpw" not in capsys.readouterr().err


def test_guard_remote_needs_exact_confirmation():
    url = "postgresql+psycopg2://u:p@db.example.com:5432/nfl_live"
    with pytest.raises(SystemExit):
        backfill.guard_database(url, "other.example.com")
    assert backfill.guard_database(url, "db.example.com") == "db.example.com"


def test_exit_rule_expected_partitions():
    exp = backfill.expected_partitions(2026, {"pbp", "ftn", "participation"})
    assert ("pbp", "2016") in exp and ("pbp", "2026") in exp
    assert ("ftn", "2021") not in exp and ("ftn", "2022") in exp and ("ftn", "2026") in exp
    assert ("participation", "2025") in exp and ("participation", "2026") not in exp
    active = {k: "active" for k in exp}
    assert backfill.missing_partitions(active, exp) == []
    active.pop(("pbp", "2020"))
    active[("ftn", "2023")] = "failed"
    assert backfill.missing_partitions(active, exp) == [("pbp", "2020"), ("ftn", "2023")]


def test_guard_local_host_wrong_port_or_name_needs_confirmation(capsys):
    # a tunnel to production on localhost: other port, or a name that is not the local dev/test db
    for url in ("postgresql+psycopg2://u:p@localhost:6543/nfl_live",
                "postgresql+psycopg2://u:p@127.0.0.1:5432/railway"):
        with pytest.raises(SystemExit) as exc:
            backfill.guard_database(url)
        assert exc.value.code == 2
        assert "REFUSED" in capsys.readouterr().err
        assert backfill.guard_database(url, "localhost" if "localhost" in url else "127.0.0.1")
    assert backfill.guard_database("postgresql+psycopg2://u:p@localhost:5432/nfl_live_test_1700000000_ab12cd34")
    assert backfill.guard_database("postgresql+psycopg2://u:p@localhost:5433/nfl_live", local_port=5433)


def test_participation_cap_comes_from_listing_not_a_constant():
    names = ["pbp_participation_2024.csv", "pbp_participation_2025.csv", "pbp_participation_2026.csv", "x.csv"]
    pub = backfill.participation_seasons_from_listing(names)
    assert pub == {2024, 2025, 2026}
    exp = backfill.expected_partitions(2026, {"participation"}, None, 2016, pub)
    assert ("participation", "2026") in exp and ("participation", "2023") not in exp
    assert backfill.expected_partitions(2026, {"participation"}) [-1] == ("participation", "2025")  # fallback


def test_participation_only_run_exits_zero():
    """--datasets participation with no pbp assets must not fail just for lacking pbp."""
    pub = {2024, 2025}
    assets = {("participation", "2024"): "active", ("participation", "2025"): "active"}
    assert backfill.exit_status(assets, {"participation"}, None, 2024, pub) == ([], True)
    assets[("participation", "2025")] = "failed"
    assert backfill.exit_status(assets, {"participation"}, None, 2024, pub) == ([("participation", "2025")], False)
    assert backfill.exit_status({}, {"participation"}, None, 2024, None)[1] is False


async def _coro(value):
    return value


def test_dry_run_never_migrates_or_writes(monkeypatch, capsys):
    import src.core.migrations as migrations
    from src.config.settings import settings

    def boom(*a, **k):
        raise AssertionError("dry run must not migrate")

    monkeypatch.setattr(migrations, "upgrade_to_head", boom)
    monkeypatch.setattr(backfill, "fetch_participation_seasons", lambda: _coro({2024, 2025}))
    monkeypatch.setattr(settings, "database_url", "postgresql+psycopg2://u:p@127.0.0.1:5432/nfl_live")
    monkeypatch.setattr(settings, "nfl_live_pg_port", 5432)
    rc = backfill.main(["--dry-run", "--migrate", "--reset", "--participation", "--seasons", "2025"])
    out = capsys.readouterr().out
    assert rc == 0 and "would migrate" in out and "would import participation:2025" in out
    assert "would reset digests" in out
    assert "participation" in [l for l in out.splitlines() if "would reset digests" in l][0]


def test_reset_targets_order_and_filter():
    assert backfill.reset_targets({"participation", "ftn", "pbp", "stats"}) == ("pbp", "ftn", "participation")
    assert backfill.reset_targets({"participation"}) == ("participation",)
    assert backfill.reset_targets({"stats", "ngs"}) == ()
