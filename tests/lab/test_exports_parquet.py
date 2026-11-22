"""Parquet exports: schema, empty output, batching, interruption, staging and ACLs (plan 15.1-27)."""
import io
import json
import os
from datetime import datetime, timezone
from types import SimpleNamespace

import pyarrow.parquet as pq
import pytest
from sqlalchemy.orm import sessionmaker

from src.config.settings import settings
from src.lab import export_writers, exports
from src.lab.export_datasets import DATASETS, PROVENANCE_COLUMNS, ExportError
from src.lab.export_writers import CapReached, ParquetExportWriter, get_writer
from src.models import LabExport
from tests._admin_helpers import HDR, add_user, bearer
from tests.lab._league import seed_league

NOW = datetime(2024, 9, 8, 16, 0, tzinfo=timezone.utc)


@pytest.fixture
def env(lab_db, lab_client, pg_db_engine, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    monkeypatch.setattr(settings, "export_dir", str(tmp_path / "exports"))
    users = {"plain": add_user(lab_db, "plain_u"), "analyst": add_user(lab_db, "analyst_u", ["analyst"]),
             "other": add_user(lab_db, "other_u", ["analyst"])}
    auth = {n: bearer(lab_db, u) for n, u in users.items()}
    seed_league(lab_db)
    factory = sessionmaker(bind=pg_db_engine, expire_on_commit=False)
    return SimpleNamespace(db=lab_db, client=lab_client, auth=auth, factory=factory, dir=tmp_path / "exports")


def post(env, who="analyst", dataset="games", **extra):
    return env.client.post("/lab/exports", json={"dataset": dataset, "format": "parquet", **extra},
                           headers={**env.auth[who], **HDR})


def meta(ds, export_id=7):
    return {"dataset": ds.id, "source_table": "t", "export_id": export_id, "exported_at": NOW,
            "filters": {"season_from": 2024}, "prov": []}


def write_bytes(ds, batches, **kw):
    sink = io.BytesIO()
    ParquetExportWriter().write(sink, ds, batches, meta(ds), **kw)
    sink.seek(0)
    return sink


def blank_rows(ds, n):
    return [tuple(f"g{i}" if j == 0 else None for j in range(len(ds.columns))) for i in range(n)]


# ---- pure writer ----------------------------------------------------------------------------------------

def test_empty_export_has_the_full_schema_and_provenance_metadata():
    ds = DATASETS["games"]
    schema = pq.read_schema(write_bytes(ds, []))
    assert schema.names == [*ds.column_names, *PROVENANCE_COLUMNS]
    info = json.loads(schema.metadata[b"lab_export"])
    assert info["dataset"] == "games" and info["export_id"] == 7 and info["filters"] == {"season_from": 2024}
    assert set(info) == {"dataset", "source_table", "export_id", "exported_at", "filters"}  # no requester identity


def test_column_kinds_map_to_arrow_types_and_nulls_stay_null():
    ds = DATASETS["games"]
    types = {f.name: str(f.type) for f in pq.read_schema(write_bytes(ds, [])) if f.name in ds.column_names}
    expected = {"text": "string", "int": "int64", "float": "double", "bool": "bool",
                "datetime": "timestamp[us, tz=UTC]"}
    for c in ds.columns:
        assert types[c.name] == expected[c.kind]
    row = [None] * len(ds.columns)
    row[0] = "=SUM(A1)"
    dt_col = next((c.name for c in ds.columns if c.kind == "datetime"), None)
    if dt_col:
        row[ds.column_names.index(dt_col)] = datetime(2024, 9, 8, 16, 0)  # naive reads back as UTC
    first = pq.read_table(write_bytes(ds, [[tuple(row)]])).to_pylist()[0]
    assert first[ds.column_names[0]] == "=SUM(A1)"           # no spreadsheet guard in typed output
    int_col = next(c.name for c in ds.columns if c.kind == "int")
    assert first[int_col] is None
    if dt_col:
        assert first[dt_col] == datetime(2024, 9, 8, 16, 0, tzinfo=timezone.utc)
    assert first["_export_id"] == 7 and first["_dataset"] == "games"


def test_several_row_groups_when_the_batch_size_is_small(monkeypatch):
    monkeypatch.setattr(export_writers, "EXPORT_BATCH_ROWS", 2)
    ds = DATASETS["games"]
    f = pq.ParquetFile(write_bytes(ds, [blank_rows(ds, 5)]))
    assert f.metadata.num_row_groups >= 3 and f.metadata.num_rows == 5


def test_the_cap_stops_a_parquet_file(monkeypatch):
    monkeypatch.setattr(export_writers, "EXPORT_BATCH_ROWS", 2)
    ds = DATASETS["games"]
    with pytest.raises(CapReached):
        write_bytes(ds, [blank_rows(ds, 6)], cap=10)


def test_a_missing_pyarrow_only_disables_parquet(monkeypatch):
    def boom():
        raise ImportError("no pyarrow")

    monkeypatch.setattr(export_writers, "_import_pyarrow", boom)
    with pytest.raises(ExportError) as err:
        get_writer("parquet")
    assert err.value.code == "format_unavailable"
    assert export_writers.available_formats() == ["csv"]


def test_the_forbidden_columns_are_absent_from_the_arrow_schema():
    for ds in DATASETS.values():
        names = pq.read_schema(write_bytes(ds, [])).names
        assert names == [*ds.column_names, *PROVENANCE_COLUMNS]
        assert not {"value_json", "source_ref"} & set(names)


# ---- route and job ----------------------------------------------------------------------------------------

def test_inline_parquet_is_sent_and_the_staged_file_is_deleted(env):
    r = post(env)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/vnd.apache.parquet"
    disposition = r.headers["content-disposition"]
    assert 'filename="games-' in disposition and disposition.endswith('.parquet"')
    table = pq.read_table(io.BytesIO(r.content))
    assert table.num_rows > 0 and table.schema.names[-5:] == list(PROVENANCE_COLUMNS)
    assert not env.dir.exists() or list(env.dir.iterdir()) == []   # staged file gone after the response
    row = env.db.query(LabExport).one()
    assert row.format == "parquet" and row.mode == "inline" and row.size_bytes == len(r.content)


def test_inline_parquet_requires_the_analyst_role(env):
    assert post(env, "plain").status_code == 403


def test_queued_parquet_downloads_with_ownership_and_uniform_404(env, monkeypatch):
    monkeypatch.setattr(settings, "lab_export_inline_max_rows", 5)
    r = post(env)
    assert r.status_code == 202
    export_id = r.json()["id"]
    assert exports.run_export_job(env.factory, export_id) == "done"
    env.db.expire_all()
    row = env.db.get(LabExport, export_id)
    assert row.file_ext == "parquet" and (env.dir / f"{row.file_token}.parquet").is_file()
    d = env.client.get(f"/lab/exports/{export_id}/download", headers=env.auth["analyst"])
    assert d.status_code == 200 and d.headers["content-type"] == "application/vnd.apache.parquet"
    assert pq.read_table(io.BytesIO(d.content)).num_rows == row.row_count
    other = env.client.get(f"/lab/exports/{export_id}/download", headers=env.auth["other"])
    assert other.status_code == 404 and other.json() == {"error": "export_unavailable", "code": "export_unavailable", "detail": "export_unavailable"}


def test_an_interrupted_parquet_job_leaves_no_file(env, monkeypatch):
    monkeypatch.setattr(settings, "lab_export_inline_max_rows", 5)
    monkeypatch.setattr(export_writers, "EXPORT_BATCH_ROWS", 2)
    original = ParquetExportWriter._table
    calls = []

    def flaky(self, *a, **k):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("secret detail /etc/passwd")
        return original(self, *a, **k)

    monkeypatch.setattr(ParquetExportWriter, "_table", flaky)
    export_id = post(env).json()["id"]
    assert exports.run_export_job(env.factory, export_id) == "failed"
    env.db.expire_all()
    row = env.db.get(LabExport, export_id)
    assert row.status == "failed" and row.error == "export failed" and row.file_token is None
    assert list(env.dir.iterdir()) == []


def test_cleanup_removes_expired_parquet_and_orphan_staged_files(env, monkeypatch):
    monkeypatch.setattr(settings, "lab_export_inline_max_rows", 5)
    export_id = post(env).json()["id"]
    exports.run_export_job(env.factory, export_id)
    env.db.expire_all()
    token = env.db.get(LabExport, export_id).file_token
    orphan = env.dir / ".tmp-deadbeefdeadbeef"
    orphan.write_bytes(b"x")
    os.utime(orphan, (0, 0))
    exports.cleanup_expired(env.factory, now=datetime.now(timezone.utc).replace(year=2099))
    assert not (env.dir / f"{token}.parquet").exists() and not orphan.exists()
