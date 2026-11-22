"""Append-only versioned analytics store (11-05 Task 2)."""
import ast
import threading
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from src.analytics import registry, store
from src.analytics.registry import MetricDefinition, SourceBinding
from src.analytics.store import AnalyticsValueIn, write_value
from src.models import AnalyticsValue
from tests._pgdb import file_engine, session_factory, two_connections

T0 = datetime(2026, 10, 1, 12, 0, 0)


def metric(**over):
    fields = dict(
        key="epa_per_play", label="EPA", unit="epa", scope="season", entity_types=("player", "team"),
        sports=("nfl", "nba"), sources=(SourceBinding("a", 3600), SourceBinding("b", 3600)),
        calc_version=2, definition_text="d",
    )
    fields.update(over)
    return MetricDefinition(**fields)


def val(**over):
    fields = dict(
        metric_key="epa_per_play", source_key="a", sport="nfl", entity_type="player", entity_key="espn:P1",
        scope="season", period_key="2026", value_num=0.1, fetched_at=T0, available_at=T0,
    )
    fields.update(over)
    return AnalyticsValueIn(**fields)


@pytest.fixture(autouse=True)
def registered():
    state = registry.snapshot_state()
    registry._metrics.clear()
    registry._loaded = True
    registry.register_metric(metric())
    yield
    registry.restore_state(state)


@pytest.fixture()
def db(tmp_path):
    engine = file_engine(tmp_path)
    session = session_factory(engine)()
    yield session
    session.close()
    engine.dispose()


def rows(db, **filters):
    return db.execute(select(AnalyticsValue).filter_by(**filters).order_by(AnalyticsValue.version)).scalars().all()


def test_versioned_append_only(db):
    first = write_value(db, val())
    assert (first.inserted, first.version, first.reason) == (True, 1, "new") and first.row_id
    again = write_value(db, val(fetched_at=T0 + timedelta(hours=1), available_at=T0 + timedelta(hours=1)))
    assert (again.inserted, again.version, again.reason, again.row_id) == (False, 1, "unchanged", first.row_id)
    changed = write_value(db, val(value_num=0.2, available_at=T0 + timedelta(hours=2)))
    assert (changed.inserted, changed.version, changed.reason) == (True, 2, "correction")
    assert [r.version for r in rows(db)] == [1, 2]
    assert rows(db)[0].calc_version == 2  # defaults to the registered calc_version


def test_a_b_a_inserts_three_versions(db):
    results = [write_value(db, val(value_num=n)) for n in (0.1, 0.2, 0.1)]
    assert [r.version for r in results] == [1, 2, 3]
    assert [r.reason for r in results] == ["new", "correction", "correction"]
    assert write_value(db, val(value_num=0.1)).reason == "unchanged"


def test_sources_do_not_overwrite(db):
    write_value(db, val(source_key="a", value_num=1.0))
    write_value(db, val(source_key="b", value_num=2.0))
    assert [(r.source_key, r.value_num) for r in db.execute(select(AnalyticsValue)).scalars()] == [("a", 1.0), ("b", 2.0)]
    assert {r.source_key for r in store.latest_rows(db, sport="nfl", entity_type="player", entity_key="espn:P1",
                                                    metric_key="epa_per_play")} == {"a", "b"}


def test_sport_is_part_of_key(db):
    assert write_value(db, val(sport="nfl")).version == 1
    assert write_value(db, val(sport="nba")).version == 1
    assert len(rows(db)) == 2


def test_available_at_required():
    with pytest.raises(TypeError):
        AnalyticsValueIn(metric_key="m", source_key="a", sport="nfl", entity_type="player", entity_key="espn:1",
                         scope="season", period_key="2026", value_num=1.0, fetched_at=T0)


def test_available_at_none_rejected(db):
    with pytest.raises(ValueError):
        write_value(db, val(available_at=None))


@pytest.mark.parametrize("over", [
    {"metric_key": "unregistered"},
    {"source_key": "zzz"},
    {"entity_type": "game"},
    {"scope": "game"},
    {"sport": "mlb"},
    {"entity_key": "P1"},
    {"entity_key": "espn:P1; DROP TABLE x"},
    {"entity_type": "player", "entity_key": "shot:1"},
    {"value_num": None},
    {"value_num": 1.0, "value_text": "x"},
    {"value_num": float("nan")},
    {"value_num": None, "value_json": "{not json"},
    {"value_num": None, "value_json": "x" * 70000},
    {"sample_size": -1},
])
def test_invalid_writes_rejected(db, over):
    with pytest.raises(ValueError):
        write_value(db, val(**over))
    assert rows(db) == []


def test_json_values_canonicalised_for_hash(db):
    one = write_value(db, val(value_num=None, value_json='{"b": 1, "a": [1, 2]}'))
    two = write_value(db, val(value_num=None, value_json={"a": [1, 2], "b": 1}))
    assert one.inserted and not two.inserted
    assert content_hash_equal()


def content_hash_equal():
    h1 = store.content_hash(0.1 + 0.2, None, None, 3)
    h2 = store.content_hash(0.3, None, None, 3)
    return h1 == h2


def test_timestamps_not_in_hash_and_aware_datetimes_normalised(db):
    aware = T0.replace(tzinfo=timezone.utc)
    write_value(db, val(available_at=aware, source_as_of=aware))
    assert rows(db)[0].available_at == T0


def test_explicit_lower_calc_version_recorded_as_given(db):
    write_value(db, val(), calc_version=1)
    assert rows(db)[0].calc_version == 1


def test_as_of_after_correction(db):
    t1, t2 = T0, T0 + timedelta(days=1)
    write_value(db, val(value_num=1.0, available_at=t1))
    write_value(db, val(value_num=2.0, available_at=t2))
    kw = dict(sport="nfl", entity_type="player", entity_key="espn:P1", metric_key="epa_per_play")
    before = store.rows_as_of(db, as_of=t2 - timedelta(seconds=1), **kw)
    after = store.rows_as_of(db, as_of=t2, **kw)
    assert [r.value_num for r in before] == [1.0] and [r.value_num for r in after] == [2.0]
    assert store.rows_as_of(db, as_of=t1 - timedelta(seconds=1), **kw) == []
    assert [r.value_num for r in store.latest_rows(db, **kw)] == [2.0]


def test_min_calc_version_filtering(db):
    kw = dict(sport="nfl", entity_type="player", entity_key="espn:P1", metric_key="epa_per_play")
    write_value(db, val(value_num=1.0), calc_version=1)
    write_value(db, val(value_num=5.0), calc_version=2)
    write_value(db, val(source_key="b", value_num=9.0), calc_version=1)
    best = {r.source_key: r.value_num for r in store.latest_rows(db, **kw)}
    assert best == {"a": 5.0, "b": 9.0}  # highest calc_version wins
    only_new = {r.source_key: r.value_num for r in store.latest_rows(db, min_calc_version_by_source={"a": 2}, **kw)}
    assert only_new == {"a": 5.0, "b": 9.0}
    hidden = {r.source_key: r.value_num for r in store.latest_rows(db, min_calc_version_by_source={"b": 2}, **kw)}
    assert hidden == {"a": 5.0}
    assert store.latest_rows(db, min_calc_version_by_source={"a": 3, "b": 3}, **kw) == []


def test_period_and_scope_filters(db):
    kw = dict(sport="nfl", entity_type="player", entity_key="espn:P1", metric_key="epa_per_play")
    write_value(db, val(period_key="2025", value_num=1.0))
    write_value(db, val(period_key="2026", value_num=2.0))
    assert len(store.latest_rows(db, **kw)) == 2
    assert [r.value_num for r in store.latest_rows(db, period_key="2025", **kw)] == [1.0]
    assert store.latest_rows(db, scope="game", **kw) == []


def test_null_like_period_key_still_deduplicates(db):
    write_value(db, val(period_key=""))
    assert not write_value(db, val(period_key=None)).inserted


def test_write_value_does_not_end_the_outer_transaction(tmp_path):
    engine = file_engine(tmp_path)
    factory = session_factory(engine)
    s1, s2 = factory(), factory()
    write_value(s1, val())
    assert rows(s2) == []  # not visible to another connection: nothing was saved
    s1.rollback()
    assert rows(s1) == []
    write_value(s1, val())
    s1.commit()
    assert len(rows(s2)) == 1


def _stale_once(monkeypatch, entity_key):
    """Make the first latest-version read for entity_key return nothing (a stale read)."""
    original = store._latest
    state = {"stale": True}

    def stale_latest(db, v, calc_version, period_key):
        if state["stale"] and v.entity_key == entity_key:
            state["stale"] = False
            return None
        return original(db, v, calc_version, period_key)

    monkeypatch.setattr(store, "_latest", stale_latest)


def test_savepoint_conflict_keeps_earlier_unit_writes(tmp_path, monkeypatch):
    """A genuine uniqueness violation rolls back only the competing insert's savepoint."""
    s1, s2 = two_connections(tmp_path)
    write_value(s1, val(entity_key="espn:EARLIER"))  # earlier valid write in the same unit
    write_value(s1, val(value_num=7.0))
    _stale_once(monkeypatch, "espn:P1")
    result = write_value(s1, val(value_num=8.0))  # stale read -> v1 collides -> retry -> v2
    assert (result.inserted, result.version, result.reason) == (True, 2, "correction")
    assert rows(s2) == []  # still one open unit: nothing saved yet
    s1.commit()  # rows (and, in the runner, the cursor) save together
    assert {(r.entity_key, r.version) for r in rows(s2)} == {("espn:EARLIER", 1), ("espn:P1", 1), ("espn:P1", 2)}


def test_savepoint_conflict_with_identical_value_reuses_row(tmp_path, monkeypatch):
    s1, _ = two_connections(tmp_path)
    first = write_value(s1, val(value_num=7.0))
    _stale_once(monkeypatch, "espn:P1")
    again = write_value(s1, val(value_num=7.0))
    assert (again.inserted, again.version, again.row_id) == (False, 1, first.row_id)
    assert len(rows(s1)) == 1


def test_second_conflict_propagates_and_session_stays_usable(tmp_path, monkeypatch):
    s1, _ = two_connections(tmp_path)
    write_value(s1, val(entity_key="espn:EARLIER"))
    write_value(s1, val(value_num=7.0))
    monkeypatch.setattr(store, "_latest", lambda *a, **k: None)  # always stale
    with pytest.raises(IntegrityError):
        write_value(s1, val(value_num=8.0))
    monkeypatch.undo()
    assert s1.execute(select(func.count()).select_from(AnalyticsValue)).scalar() == 2


def test_concurrent_writers_single_version(tmp_path):
    engine = file_engine(tmp_path)
    factory = session_factory(engine)
    barrier = threading.Barrier(2)
    results, errors = [], []

    def worker():
        session = factory()
        try:
            barrier.wait(timeout=10)
            results.append(write_value(session, val()))
            session.commit()
        except Exception as exc:  # pragma: no cover - failure path is asserted below
            errors.append(exc)
            session.rollback()
        finally:
            session.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert errors == []
    check = factory()
    assert [r.version for r in rows(check)] == [1]
    assert sorted(r.reason for r in results) == ["new", "unchanged"]


def test_triggers_reject_raw_update_and_delete(db):
    write_value(db, val())
    db.commit()
    with pytest.raises(DBAPIError):
        db.execute(text("UPDATE analytics_values SET value_num = 99"))
    db.rollback()
    with pytest.raises(DBAPIError):
        db.execute(text("DELETE FROM analytics_values"))
    db.rollback()
    assert rows(db)[0].value_num == 0.1


def test_no_update_or_delete_in_store_source():
    path = Path(store.__file__)
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    banned_attrs = {"update", "delete", "commit", "rollback", "merge"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            assert node.func.attr not in banned_attrs, node.func.attr
        if isinstance(node, ast.ImportFrom):
            assert not any(a.name in {"update", "delete"} for a in node.names)
    for token in (".update(", "delete(", "DELETE", "UPDATE", "commit()"):
        assert token not in source, token
