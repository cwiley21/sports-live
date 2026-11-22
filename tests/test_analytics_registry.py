"""Metric registry rules (11-05 Task 1)."""
import dataclasses
import sys
import textwrap

import pytest

import src.analytics.metrics as metrics_pkg
from src.analytics import registry
from src.analytics.registry import MetricDefinition, SourceBinding


def defn(**over):
    fields = dict(
        key="epa_per_play", label="EPA per play", unit="epa", scope="season",
        entity_types=("player",), sports=("nfl",),
        sources=(SourceBinding("nflverse", 3600), SourceBinding("derived", 7200)),
        calc_version=1, definition_text="Expected points added per play.",
    )
    fields.update(over)
    return MetricDefinition(**fields)


@pytest.fixture(autouse=True)
def clean():
    state = registry.snapshot_state()
    registry._metrics.clear()
    registry._loaded = True
    yield
    registry.restore_state(state)


def test_register_and_get():
    d = registry.register_metric(defn())
    assert registry.get_metric("epa_per_play") is d
    assert registry.all_metrics() == [d]
    with pytest.raises(KeyError):
        registry.get_metric("nope")


def test_definitions_are_frozen_and_sources_is_tuple():
    d = registry.register_metric(defn())
    assert isinstance(d.sources, tuple)
    with pytest.raises(dataclasses.FrozenInstanceError):
        d.sources = ()
    with pytest.raises(dataclasses.FrozenInstanceError):
        d.sources[0].stale_after_seconds = 1
    with pytest.raises(TypeError):
        d.sources[0] = d.sources[1]


@pytest.mark.parametrize("over", [
    {"key": "epa.per_play"},
    {"key": "EpaPerPlay"},
    {"key": "nflverse_epa_per_play"},  # source-prefixed and nflverse is a binding
    {"key": "derived_x"},
    {"key": "espn_points"},  # known provider prefix even though not a binding
    {"sources": ()},
    {"sources": (SourceBinding("a", 1), SourceBinding("a", 2))},
    {"calc_version": 1, "sources": (SourceBinding("a", 1, min_calc_version=2),)},
    {"scope": "career"},
    {"entity_types": ("coach",)},
    {"sports": ("nhl",)},
    {"sources": (SourceBinding("a", 0),)},
    {"sources": (SourceBinding("a", -5),)},
    {"sources": [SourceBinding("a", 5)]},
])
def test_rejections(over):
    with pytest.raises(ValueError):
        registry.register_metric(defn(**over))


def test_duplicate_key_rejected():
    registry.register_metric(defn())
    with pytest.raises(ValueError):
        registry.register_metric(defn())


def test_prefix_rule_only_applies_to_whole_source_prefix():
    registry.register_metric(defn(key="nflversey_value"))  # "nflversey" is not "nflverse_"
    registry.register_metric(defn(key="epa_nflverse"))


def test_order_only_bump_is_representable():
    old = defn(calc_version=1)
    new = defn(calc_version=2, sources=tuple(reversed(old.sources)))
    assert registry.is_order_only_bump(old, new)
    for binding in new.sources:
        assert binding.min_calc_version == 1  # an order-only bump leaves min_calc_version alone
    registry.register_metric(new)


def test_formula_change_is_not_order_only():
    old = defn(calc_version=1)
    raised = tuple(dataclasses.replace(b, min_calc_version=2) for b in old.sources)
    assert not registry.is_order_only_bump(old, defn(calc_version=2, sources=raised))
    assert not registry.is_order_only_bump(old, defn(calc_version=2, sources=old.sources[:1]))
    assert not registry.is_order_only_bump(old, defn(calc_version=2, definition_text="new formula"))
    assert not registry.is_order_only_bump(old, old)
    assert not registry.is_order_only_bump(old, defn(key="other"))


def test_snapshot_restore_roundtrip():
    registry.register_metric(defn())
    state = registry.snapshot_state()
    registry.register_metric(defn(key="second_metric"))
    registry.restore_state(state)
    assert [m.key for m in registry.all_metrics()] == ["epa_per_play"]


def test_derived_labels():
    assert registry.DERIVED_SOURCE_LABELS == {"derived": "Derived by NFL Live"}


def test_ensure_loaded_discovers_dropped_in_module_once(tmp_path, monkeypatch):
    (tmp_path / "zz_metric.py").write_text(textwrap.dedent("""
        CALLS = []
        def register():
            from src.analytics import registry
            CALLS.append(1)
            registry.register_metric(registry.MetricDefinition(
                key="zz_dropin_metric", label="Z", unit="x", scope="game", entity_types=("team",),
                sports=("nba",), sources=(registry.SourceBinding("derived", 60),), calc_version=1,
                definition_text="d"))
    """), encoding="utf-8")
    (tmp_path / "zz_noreg.py").write_text("X = 1\n", encoding="utf-8")
    monkeypatch.setattr(metrics_pkg, "__path__", list(metrics_pkg.__path__) + [str(tmp_path)])
    monkeypatch.syspath_prepend(str(tmp_path))
    registry._loaded = False
    try:
        registry.ensure_loaded()
        registry.ensure_loaded()
        assert registry.get_metric("zz_dropin_metric").scope == "game"
        assert sys.modules["src.analytics.metrics.zz_metric"].CALLS == [1]
    finally:
        for name in [n for n in sys.modules if n.startswith("src.analytics.metrics.zz_")]:
            del sys.modules[name]


def test_failing_metric_module_is_skipped(tmp_path, monkeypatch):
    """LO-01: a failing register() is logged and skipped; discovery completes once."""
    (tmp_path / "zz_bad_metric.py").write_text(
        "def register():\n    raise ValueError('bad metric')\n", encoding="utf-8")
    monkeypatch.setattr(metrics_pkg, "__path__", list(metrics_pkg.__path__) + [str(tmp_path)])
    monkeypatch.syspath_prepend(str(tmp_path))
    registry._loaded = False
    try:
        registry.ensure_loaded()  # does not raise
        assert registry._loaded is True
        before = len(registry.all_metrics())
        registry.ensure_loaded()
        assert len(registry.all_metrics()) == before
    finally:
        for name in [n for n in sys.modules if n.startswith("src.analytics.metrics.zz_")]:
            del sys.modules[name]


def test_registry_is_isolated_between_tests_first():
    registry.register_metric(defn(key="isolation_probe"))


def test_registry_is_isolated_between_tests_second():
    assert [m.key for m in registry.all_metrics()] == []
