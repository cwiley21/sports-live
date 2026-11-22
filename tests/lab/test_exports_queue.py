"""Queued exports: job, atomic files, the cap, download, expiry and cleanup (plan 15.1-22)."""
import asyncio
import csv
import io
import os
import re
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from src.config.settings import settings
from src.core.roles import revoke_role
from src.lab import exports
from src.models import LabExport, ProviderJob
from tests._admin_helpers import HDR, add_user, bearer
from tests.lab._league import seed_league


@pytest.fixture
def env(lab_db, lab_client, pg_db_engine, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    monkeypatch.setattr(settings, "export_dir", str(tmp_path / "exports"))
    monkeypatch.setattr(settings, "lab_export_inline_max_rows", 5)  # the 12 league games always go through the queue
    users = {"plain": add_user(lab_db, "plain_u"), "analyst": add_user(lab_db, "analyst_u", ["analyst"]),
             "other": add_user(lab_db, "other_u", ["analyst"]), "admin": add_user(lab_db, "admin_u", ["admin"])}
    auth = {name: bearer(lab_db, user) for name, user in users.items()}
    seed_league(lab_db)
    factory = sessionmaker(bind=pg_db_engine, expire_on_commit=False)
    return SimpleNamespace(db=lab_db, client=lab_client, users=users, auth=auth, factory=factory,
                           dir=tmp_path / "exports")


def request_export(env, who="analyst", dataset="games", filters=None):
    r = env.client.post("/lab/exports", json={"dataset": dataset, "filters": filters or {}},
                        headers={**env.auth[who], **HDR})
    return r


def queued_and_run(env, who="analyst", **kw):
    r = request_export(env, who, **kw)
    assert r.status_code == 202, r.text
    export_id = r.json()["id"]
    status = exports.run_export_job(env.factory, export_id)
    env.db.expire_all()
    return export_id, status


def get(env, path, who):
    return env.client.get(path, headers=env.auth[who])


def files(env):
    return sorted(p.name for p in env.dir.iterdir()) if env.dir.exists() else []


# ---- enqueue ------------------------------------------------------------------------------------------------

def test_a_large_request_is_queued_with_one_lab_export_job(env):
    r = request_export(env)
    assert r.status_code == 202
    body = r.json()
    assert body["status"] == "queued" and body["mode"] == "queued" and body["download_url"] is None
    env.db.expire_all()
    export = env.db.execute(select(LabExport)).scalar_one()
    job = env.db.execute(select(ProviderJob)).scalar_one()
    assert export.requested_by == f"user:{env.users['analyst'].id}" and export.job_id == job.id
    assert job.job_type == "lab_export" and job.partition_key == str(export.id)
    assert job.max_attempts == 1 and job.provider is None


def test_a_disabled_lab_runner_refuses_a_queued_export_with_503(env, monkeypatch):
    """SRV-WR-06: a queued export would never be claimed with the Lab tick off; nothing is recorded."""
    monkeypatch.setattr(settings, "lab_runner_enabled", False)
    r = request_export(env)
    assert r.status_code == 503 and r.json() == {"error": "lab_runner_disabled", "code": "lab_runner_disabled"}
    env.db.expire_all()
    assert env.db.execute(select(func.count()).select_from(LabExport)).scalar() == 0


def test_more_than_two_open_exports_is_429(env):
    assert request_export(env).status_code == 202
    assert request_export(env, filters={"season_from": 2023}).status_code == 202
    r = request_export(env, filters={"season_from": 2024})
    assert r.status_code == 429 and r.json() == {"error": "too_many_open_exports", "code": "too_many_open_exports"}
    assert request_export(env, "other").status_code == 202           # the limit is per user


# ---- the job and the file -------------------------------------------------------------------------------------

def test_the_job_writes_an_opaque_token_file_and_the_owner_downloads_it(env):
    export_id, status = queued_and_run(env)
    assert status == "done"
    export = env.db.get(LabExport, export_id)
    assert export.status == "done" and export.row_count == 12 and export.file_ext == "csv"
    assert re.fullmatch(r"[0-9a-f]{64}", export.file_token)
    assert files(env) == [f"{export.file_token}.csv"]                       # no temp file left behind
    ttl = export.expires_at - export.finished_at
    assert timedelta(hours=23, minutes=50) < ttl < timedelta(hours=24, minutes=10)
    view = get(env, f"/lab/exports/{export_id}", "analyst").json()
    assert view["status"] == "done" and view["download_url"] == f"/lab/exports/{export_id}/download"
    r = get(env, view["download_url"], "analyst")
    assert r.status_code == 200 and r.headers["cache-control"] == "private, no-store"
    assert r.headers["content-disposition"] == f'attachment; filename="games-{export_id}.csv"'
    rows = list(csv.reader(io.StringIO(r.content.decode())))
    assert len(rows) == 13 and dict(zip(rows[0], rows[1]))["_export_id"] == str(export_id)
    assert r.content == (env.dir / f"{export.file_token}.csv").read_bytes()
    assert get(env, view["download_url"], "admin").status_code == 200       # an admin may download any export


def test_tokens_differ_between_exports(env):
    a, _ = queued_and_run(env)
    b, _ = queued_and_run(env)
    assert env.db.get(LabExport, a).file_token != env.db.get(LabExport, b).file_token


def test_another_users_export_is_the_same_404_as_a_missing_one(env):
    export_id, _ = queued_and_run(env)
    mine = get(env, f"/lab/exports/{export_id}/download", "analyst")
    theirs = get(env, f"/lab/exports/{export_id}/download", "other")
    missing = get(env, "/lab/exports/999999/download", "other")
    assert mine.status_code == 200 and theirs.status_code == 404 and missing.status_code == 404
    assert theirs.content == missing.content and theirs.json() == {"error": "export_unavailable", "code": "export_unavailable", "detail": "export_unavailable"}
    assert get(env, f"/lab/exports/{export_id}", "other").content == get(env, "/lab/exports/999999", "other").content


def test_list_shows_own_exports_and_admin_sees_all(env):
    a, _ = queued_and_run(env)
    b, _ = queued_and_run(env, "other")
    own = get(env, "/lab/exports", "analyst").json()["exports"]
    assert [e["id"] for e in own] == [a]
    assert [e["id"] for e in get(env, "/lab/exports", "admin").json()["exports"]] == [b, a]
    assert get(env, "/lab/exports", "plain").status_code == 403
    assert env.client.get("/lab/exports").status_code == 401


def test_a_revoked_role_fails_the_job_and_blocks_download(env):
    export_id, _ = queued_and_run(env)
    revoke_role(env.db, target_user_id=env.users["analyst"].id, role="analyst", actor_user_id=None, source="cli")
    assert get(env, f"/lab/exports/{export_id}/download", "analyst").status_code == 403
    export_id, status = queued_and_run(env, "other")
    assert status == "done"
    revoke_role(env.db, target_user_id=env.users["other"].id, role="analyst", actor_user_id=None, source="cli")
    row = LabExport(requested_by=f"user:{env.users['other'].id}", dataset="games", format="csv", filters_json={},
                    mode="queued", status="queued")
    env.db.add(row)
    env.db.commit()
    assert exports.run_export_job(env.factory, row.id) == "failed"
    env.db.expire_all()
    assert env.db.get(LabExport, row.id).status == "failed" and env.db.get(LabExport, row.id).error == "not_entitled"
    assert len(files(env)) == 2                                      # no new file for the refused job


# ---- failure, cap, traversal, expiry ----------------------------------------------------------------------------

def test_an_interrupted_writer_leaves_no_temp_file_and_a_fixed_message(env, monkeypatch):
    def boom(dataset, batches, prov):
        yield b"header\r\n"
        raise RuntimeError("secret detail /etc/passwd")

    monkeypatch.setattr(exports, "csv_chunks", boom)
    export_id, status = queued_and_run(env)
    assert status == "failed"
    export = env.db.get(LabExport, export_id)
    assert export.status == "failed" and export.error == "export failed" and export.file_token is None
    assert files(env) == []


def test_the_second_export_over_the_cap_fails_and_leaves_no_file(env, monkeypatch):
    first, status = queued_and_run(env)
    assert status == "done"
    size = env.db.get(LabExport, first).size_bytes
    monkeypatch.setattr(settings, "lab_export_max_total_bytes", size + 10)
    second, status = queued_and_run(env)
    assert status == "failed"
    row = env.db.get(LabExport, second)
    assert row.status == "failed" and row.error == "export cap reached" and row.file_token is None
    assert files(env) == [f"{env.db.get(LabExport, first).file_token}.csv"]


def test_an_expired_file_not_yet_cleaned_up_still_counts_toward_the_cap(env, monkeypatch):
    """SRV-WR-07: a done row whose expiry passed still has its file on disk until cleanup runs."""
    first, status = queued_and_run(env)
    assert status == "done"
    row = env.db.get(LabExport, first)
    row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)   # expired, cleanup has not run yet
    env.db.commit()
    monkeypatch.setattr(settings, "lab_export_max_total_bytes", row.size_bytes + 10)
    second, status = queued_and_run(env)
    assert status == "failed" and env.db.get(LabExport, second).error == "export cap reached"


def test_expiry_is_measured_from_finalize_time_not_job_start(env):
    """SRV-WR-07: a long job keeps its full 24-hour life."""
    r = request_export(env)
    started = datetime.now(timezone.utc) - timedelta(hours=5)              # the job started five hours ago
    assert exports.run_export_job(env.factory, r.json()["id"], now=started) == "done"
    env.db.expire_all()
    row = env.db.get(LabExport, r.json()["id"])
    life = row.expires_at - row.finished_at
    assert life == timedelta(hours=int(settings.lab_export_ttl_hours))
    assert row.expires_at > datetime.now(timezone.utc) + timedelta(hours=int(settings.lab_export_ttl_hours) - 1)


def test_a_file_larger_than_the_cap_alone_is_refused_before_it_is_finished(env, monkeypatch):
    monkeypatch.setattr(settings, "lab_export_max_total_bytes", 200)
    export_id, status = queued_and_run(env)
    assert status == "failed" and env.db.get(LabExport, export_id).error == "export cap reached"
    assert files(env) == []


@pytest.mark.parametrize("token", ["../../etc/passwd", "a/b", "..", "A" * 64, "g" * 64, "0" * 63, "0" * 65, "",
                                   None, "..\\" + "0" * 61])
def test_a_bad_token_is_refused_before_any_file_access(env, token):
    with pytest.raises(exports.InvalidToken):
        exports.token_path(token)


def test_a_stored_traversal_token_downloads_as_unavailable(env):
    export_id, _ = queued_and_run(env)
    row = env.db.get(LabExport, export_id)
    row.file_token = "../" + "0" * 61
    env.db.commit()
    r = get(env, f"/lab/exports/{export_id}/download", "analyst")
    assert r.status_code == 404 and r.json() == {"error": "export_unavailable", "code": "export_unavailable", "detail": "export_unavailable"}


def test_an_expired_export_is_410_and_so_is_a_wiped_disk(env):
    export_id, _ = queued_and_run(env)
    row = env.db.get(LabExport, export_id)
    token = row.file_token
    os.remove(env.dir / f"{token}.csv")
    r = get(env, f"/lab/exports/{export_id}/download", "analyst")
    assert r.status_code == 410 and r.json()["code"] == "export_expired"
    row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    env.db.commit()
    r = get(env, f"/lab/exports/{export_id}/download", "analyst")
    assert r.status_code == 410 and r.json() == {"error": "export_expired", "code": "export_expired", "detail": "export_expired"}
    assert get(env, f"/lab/exports/{export_id}", "analyst").json()["status"] == "expired"


def test_a_queued_export_is_not_downloadable_yet(env):
    r = request_export(env)
    d = get(env, f"/lab/exports/{r.json()['id']}/download", "analyst")
    assert d.status_code == 409
    assert d.json() == {"error": "export_not_ready", "code": "export_not_ready", "detail": "export_not_ready"}


def test_a_failed_export_download_is_a_terminal_export_failed(env):
    """SRV-WR-01: a failed export never answers export_not_ready (which reads as still running)."""
    r = request_export(env)
    row = env.db.get(LabExport, r.json()["id"])
    row.status, row.error = "failed", exports.MSG_FAILED
    env.db.commit()
    d = get(env, f"/lab/exports/{row.id}/download", "analyst")
    assert d.status_code == 409
    assert d.json() == {"error": "export_failed", "code": "export_failed", "detail": "export_failed"}
    assert d.headers["cache-control"] == "private"


# ---- cleanup ------------------------------------------------------------------------------------------------------

def test_cleanup_deletes_expired_files_and_old_temp_files_and_is_idempotent(env):
    export_id, _ = queued_and_run(env)
    kept_id, _ = queued_and_run(env)
    row = env.db.get(LabExport, export_id)
    old_file = env.dir / f"{row.file_token}.csv"
    kept_file = env.dir / f"{env.db.get(LabExport, kept_id).file_token}.csv"
    row.expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
    env.db.commit()
    old_tmp, new_tmp = env.dir / ".tmp-aaaa", env.dir / ".tmp-bbbb"
    old_tmp.write_bytes(b"x")
    new_tmp.write_bytes(b"x")
    past = time.time() - 7200
    os.utime(old_tmp, (past, past))
    assert exports.cleanup_expired(env.factory) == {"expired": 1, "files_deleted": 1, "tmp_deleted": 1}
    assert not old_file.exists() and kept_file.exists() and not old_tmp.exists() and new_tmp.exists()
    env.db.expire_all()
    assert env.db.get(LabExport, export_id).status == "expired"
    assert exports.cleanup_expired(env.factory) == {"expired": 0, "files_deleted": 0, "tmp_deleted": 0}


def test_cleanup_with_no_export_directory_is_a_no_op(env):
    assert not env.dir.exists()
    assert exports.cleanup_expired(env.factory) == {"expired": 0, "files_deleted": 0, "tmp_deleted": 0}


# ---- the job handler ---------------------------------------------------------------------------------------------

def test_the_handler_runs_the_export_in_a_thread_and_fails_the_job_when_it_did_not_finish(monkeypatch):
    from src.lab import jobs as lab_jobs
    seen = {}

    def fake(factory, export_id):
        seen["id"] = export_id
        return "failed"

    monkeypatch.setattr(exports, "run_export_job", fake)
    beats = []

    async def heartbeat():
        beats.append(1)

    ctx = SimpleNamespace(partition_key="41", heartbeat=heartbeat)
    handler = lab_jobs.LabExportHandler()
    unit = asyncio.run(handler.fetch(ctx))
    assert seen["id"] == 41 and unit.payload == {"status": "failed"}
    with pytest.raises(ValueError):
        handler.apply(ctx, None, unit)
    handler.apply(ctx, None, SimpleNamespace(payload={"status": "done"}))
    with pytest.raises(ValueError):
        asyncio.run(handler.fetch(SimpleNamespace(partition_key="4; DROP", heartbeat=heartbeat)))
