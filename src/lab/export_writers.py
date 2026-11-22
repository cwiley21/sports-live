"""Export writers (plan 15.1-27, D-22, LAB-151-06): one interface, a CSV writer and a Parquet writer.

Learner notes
-------------
* A writer takes an open binary file object, the dataset, an iterable of row batches and a `meta` dict (dataset,
  source_table, export_id, exported_at, filters, prov) and writes the whole export. It returns the bytes written.
* `get_writer(fmt)` looks the format up in the fixed WRITERS registry. Anything not listed, or a format whose
  library cannot be imported, fails with the fixed code `format_unavailable`.
* This module never imports pyarrow at import time; only the Parquet writer imports it, when it is asked to work.
"""
from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Iterator, Optional

from src.lab.export_datasets import PROVENANCE_COLUMNS, Dataset, ExportError

FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
EXPORT_BATCH_ROWS = 5000  # rows per Parquet record batch (one row group each); tests patch this down


class CapReached(Exception):
    """Finishing this file would push the unexpired exports over lab_export_max_total_bytes."""


# ---- CSV helpers (moved from exports.py; exports.py re-exports them) ----------------------------------------

def guard_text(value: str) -> str:
    """Prefix a single quote when a spreadsheet would read the text as a formula."""
    return "'" + value if value.startswith(FORMULA_PREFIXES) else value


def format_cell(value: Any, kind: str) -> Any:
    if value is None:
        return ""
    if kind == "bool":
        return "true" if value else "false"
    if kind == "datetime":
        return value.isoformat() if hasattr(value, "isoformat") else guard_text(str(value))
    if kind == "text":
        return guard_text(value if isinstance(value, str) else str(value))
    return value  # int and float are written as plain numbers


def csv_header(dataset: Dataset) -> list:
    return [*dataset.column_names, *PROVENANCE_COLUMNS]


def csv_chunks(dataset: Dataset, row_batches: Iterable, prov: list) -> Iterator[bytes]:
    """UTF-8 CSV bytes: the header first (also for an empty result), then one chunk per row batch."""
    kinds = [c.kind for c in dataset.columns]
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(csv_header(dataset))
    yield buf.getvalue().encode("utf-8")
    for batch in row_batches:
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\r\n")
        for row in batch:
            writer.writerow([*[format_cell(v, k) for v, k in zip(row, kinds)], *prov])
        yield buf.getvalue().encode("utf-8")


# ---- writers ------------------------------------------------------------------------------------------------

class ExportWriter:
    """Protocol: `write(sink, dataset, batches, meta, cap=None) -> size_in_bytes`."""

    fmt = ""
    ext = ""
    content_type = ""

    @classmethod
    def available(cls) -> bool:
        return True

    def write(self, sink, dataset: Dataset, batches: Iterable, meta: dict, cap: Optional[int] = None) -> int:
        raise NotImplementedError


class CsvExportWriter(ExportWriter):
    fmt = "csv"
    ext = "csv"
    content_type = "text/csv; charset=utf-8"

    def __init__(self, chunker: Optional[Callable] = None):
        self.chunker = chunker or csv_chunks

    def write(self, sink, dataset, batches, meta, cap=None) -> int:
        size = 0
        for chunk in self.chunker(dataset, batches, meta["prov"]):
            size += len(chunk)
            if cap is not None and size > cap:
                raise CapReached()
            sink.write(chunk)
        return size


def _import_pyarrow():
    import pyarrow as pa
    import pyarrow.parquet as pq
    return pa, pq


def _utc(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    return value


class ParquetExportWriter(ExportWriter):
    fmt = "parquet"
    ext = "parquet"
    content_type = "application/vnd.apache.parquet"
    META_KEY = b"lab_export"

    @classmethod
    def available(cls) -> bool:
        try:
            _import_pyarrow()
        except ImportError:
            return False
        return True

    @staticmethod
    def arrow_type(pa, kind: str):
        return {"text": pa.string(), "int": pa.int64(), "float": pa.float64(), "bool": pa.bool_(),
                "datetime": pa.timestamp("us", tz="UTC"), "json": pa.string()}[kind]

    def build_schema(self, pa, dataset: Dataset, meta: dict):
        fields = [pa.field(c.name, self.arrow_type(pa, c.kind)) for c in dataset.columns]
        prov_types = {"_dataset": pa.string(), "_source_table": pa.string(), "_export_id": pa.int64(),
                      "_exported_at": pa.timestamp("us", tz="UTC"), "_filters": pa.string()}
        fields += [pa.field(name, prov_types[name]) for name in PROVENANCE_COLUMNS]
        info = {"dataset": meta["dataset"], "source_table": meta["source_table"], "export_id": int(meta["export_id"]),
                "exported_at": meta["exported_at"].isoformat(), "filters": meta["filters"]}
        return pa.schema(fields, metadata={self.META_KEY: json.dumps(info, sort_keys=True).encode("utf-8")})

    def _table(self, pa, schema, dataset: Dataset, rows: list, meta: dict):
        kinds = [c.kind for c in dataset.columns]
        n = len(dataset.columns)
        arrays = []
        for i, kind in enumerate(kinds):
            values = [r[i] for r in rows]
            if kind == "datetime":
                values = [_utc(v) for v in values]
            elif kind == "text":
                values = [None if v is None else (v if isinstance(v, str) else str(v)) for v in values]
            arrays.append(pa.array(values, type=schema.field(i).type))
        count = len(rows)
        prov = [meta["dataset"], meta["source_table"], int(meta["export_id"]), _utc(meta["exported_at"]),
                json.dumps(meta["filters"], sort_keys=True, separators=(",", ":"))]
        for j, value in enumerate(prov):
            arrays.append(pa.array([value] * count, type=schema.field(n + j).type))
        return pa.Table.from_arrays(arrays, schema=schema)

    def write(self, sink, dataset, batches, meta, cap=None) -> int:
        pa, pq = _import_pyarrow()
        schema = self.build_schema(pa, dataset, meta)
        writer = pq.ParquetWriter(sink, schema)
        buffer: list = []

        def flush():
            nonlocal buffer
            if buffer:
                writer.write_table(self._table(pa, schema, dataset, buffer, meta))
                buffer = []
                if cap is not None and sink.tell() > cap:
                    raise CapReached()

        try:
            for batch in batches:
                for row in batch:
                    buffer.append(row)
                    if len(buffer) >= EXPORT_BATCH_ROWS:
                        flush()
            flush()
        finally:
            writer.close()  # writes the footer; an exception afterwards still deletes the temp file upstream
        size = sink.tell()
        if cap is not None and size > cap:
            raise CapReached()
        return int(size)


WRITERS: dict = {"csv": CsvExportWriter, "parquet": ParquetExportWriter}


def get_writer(fmt: Any, **kwargs) -> ExportWriter:
    cls = WRITERS.get(fmt) if isinstance(fmt, str) else None
    if cls is None or not cls.available():
        raise ExportError("format_unavailable", "format")
    return cls(**kwargs)


def available_formats() -> list:
    return [name for name, cls in WRITERS.items() if cls.available()]
