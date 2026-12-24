"""Pure provider contracts and registry (11-04 Task 1). No ESPN/Odds API packages needed."""
import sys
import textwrap

import pytest

import src.providers as providers_pkg
from src.config.settings import Settings
from src.providers import base, registry
from src.providers.base import ProviderSpec


class _ScoresPort:
    async def fetch_final_scores(self, sport, game_keys=None, *, request_context):
        return []


def make_spec(key="syn", **over):
    fields = dict(
        key=key, label="Synthetic", capabilities=frozenset({base.SCORES}), sports=frozenset({"nfl"}),
        enabled_setting=None, credential_settings=(), pool=key, breaker_name=key, adapter=_ScoresPort(),
    )
    fields.update(over)
    return ProviderSpec(**fields)


@pytest.fixture()
def clean_registry():
    state = registry.snapshot_state()
    registry._specs.clear()
    registry._aliases.clear()
    registry._loaded = True  # no discovery for pure-spec tests
    yield
    registry.restore_state(state)


def test_all_nine_capability_ports_exist_and_operations_map():
    assert base.CAPABILITIES == {"scores", "box_score", "injuries", "roster", "analytics",
                                 "live_scoreboard", "game_summary", "live_plays", "live_boxscore"}
    assert set(base.OPERATIONS) == base.CAPABILITIES
    assert [base.OPERATIONS[c] for c in ("live_scoreboard", "game_summary", "live_plays", "live_boxscore")] == [
        "fetch_live_scoreboard", "fetch_game_summary", "fetch_live_plays", "fetch_live_boxscore"]
    for name in ("ScoresAdapter", "BoxScoreAdapter", "InjuriesAdapter", "RosterAdapter", "AnalyticsAdapter"):
        assert hasattr(base, name)
    assert base.SPORTS == ("nfl", "nba", "mlb")


def test_register_and_alias_resolution(clean_registry):
    spec = registry.register_provider(make_spec(aliases=("syn_alias", "other")))
    assert registry.get_provider("syn") is spec
    assert registry.get_provider("syn_alias") is spec
    assert registry.canonical_key("other") == "syn"
    with pytest.raises(KeyError):
        registry.get_provider("nope")
    assert registry.all_providers() == [spec]


def test_duplicate_key_and_alias_rejected(clean_registry):
    registry.register_provider(make_spec(aliases=("a1",)))
    with pytest.raises(ValueError):
        registry.register_provider(make_spec())
    with pytest.raises(ValueError):
        registry.register_provider(make_spec("syn2", aliases=("a1",)))
    with pytest.raises(ValueError):
        registry.register_provider(make_spec("syn2", aliases=("syn",)))
    with pytest.raises(ValueError):
        registry.register_provider(make_spec("a1"))


@pytest.mark.parametrize("over", [
    {"key": "Bad-Key"},
    {"capabilities": frozenset({"warp"})},
    {"sports": frozenset({"nhl"})},
    {"access_class": "secret"},
    {"budget_kind": "weird"},
    {"budget_kind": "provider_reported", "budget_period": "year", "request_costs": {"fetch_final_scores": 1}},
    {"adapter": None},
    {"budget_kind": "provider_reported", "budget_period": "month"},
    {"budget_kind": "provider_reported", "budget_period": "month", "request_costs": {"fetch_final_scores": 0}},
])
def test_invalid_specs_rejected(clean_registry, over):
    with pytest.raises(ValueError):
        registry.register_provider(make_spec(**over))


def test_budgeted_spec_with_positive_cost_accepted(clean_registry):
    registry.register_provider(make_spec(
        budget_kind="provider_reported", budget_period="month", request_costs={"fetch_final_scores": 2}))


def test_spec_is_frozen_and_keyword_only():
    spec = make_spec()
    with pytest.raises(Exception):
        spec.key = "x"
    with pytest.raises(TypeError):
        ProviderSpec("a", "b", frozenset(), frozenset())


def test_provider_state_reads_settings_lazily(clean_registry, monkeypatch):
    from src.config import settings
    spec = registry.register_provider(make_spec(enabled_setting="nflverse_enabled", credential_settings=("odds_api_key",)))
    monkeypatch.setattr(settings, "nflverse_enabled", False)
    monkeypatch.setattr(settings, "odds_api_key", None)
    assert registry.provider_state(spec) == base.ProviderState(False, False)
    monkeypatch.setattr(settings, "nflverse_enabled", True)
    assert registry.provider_state("syn") == base.ProviderState(True, False)
    monkeypatch.setattr(settings, "odds_api_key", "fake")
    assert registry.provider_state("syn") == base.ProviderState(True, True)


def test_spec_repr_and_label_hold_no_credential_value(clean_registry):
    fake = Settings.model_construct(odds_api_key="sk-super-secret-value")
    spec = make_spec(credential_settings=("odds_api_key",))
    assert fake.odds_api_key not in repr(spec) and fake.odds_api_key not in spec.label
    assert "odds_api_key" in repr(spec)


def test_settings_fields_named_by_specs_are_declared():
    fields = Settings.model_fields
    for name in ("odds_api_key", "live_odds_api_credit_cap_per_month", "nflverse_enabled",
                 "sportradar_enabled", "nba_stats_enabled"):
        assert name in fields
    for name in ("nflverse_enabled", "sportradar_enabled", "nba_stats_enabled"):
        assert fields[name].default is False


def test_snapshot_restore_roundtrip(clean_registry):
    registry.register_provider(make_spec())
    state = registry.snapshot_state()
    registry.register_provider(make_spec("later", aliases=("l1",)))
    registry.restore_state(state)
    assert [s.key for s in registry.all_providers()] == ["syn"]
    with pytest.raises(KeyError):
        registry.get_provider("l1")


def test_discovery_loads_dropped_in_package_once(tmp_path, monkeypatch, clean_registry):
    pkg = tmp_path / "zz_dropin"
    pkg.mkdir()
    (pkg / "__init__.py").write_text(textwrap.dedent("""
        CALLS = []
        def register():
            from src.providers import registry, base
            CALLS.append(1)
            class P:
                async def fetch_final_scores(self, sport, game_keys=None, *, request_context):
                    return []
            registry.register_provider(base.ProviderSpec(
                key="zz_dropin", label="Drop", capabilities=frozenset({base.SCORES}),
                sports=frozenset({"nfl"}), pool="zz", breaker_name="zz", adapter=P()))
    """), encoding="utf-8")
    (tmp_path / "plain_module.py").write_text("raise RuntimeError('modules are not imported')", encoding="utf-8")
    (tmp_path / "zz_noreg").mkdir()
    (tmp_path / "zz_noreg" / "__init__.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(providers_pkg, "__path__", list(providers_pkg.__path__) + [str(tmp_path)])
    monkeypatch.syspath_prepend(str(tmp_path))
    registry._loaded = False
    try:
        registry.ensure_loaded()
        registry.ensure_loaded()
        assert registry.get_provider("zz_dropin").label == "Drop"
        mod = sys.modules["src.providers.zz_dropin"]
        assert mod.CALLS == [1]
    finally:
        for name in [n for n in sys.modules if n.startswith("src.providers.zz_")]:
            del sys.modules[name]


def test_failing_package_is_skipped_and_discovery_not_poisoned(tmp_path, monkeypatch, clean_registry):
    """LO-01: one bad register() must not break later lookups with 'duplicate provider key'."""
    (tmp_path / "zz_bad").mkdir()
    (tmp_path / "zz_bad" / "__init__.py").write_text(
        "def register():\n    raise ValueError('bad spec')\n", encoding="utf-8")
    monkeypatch.setattr(providers_pkg, "__path__", list(providers_pkg.__path__) + [str(tmp_path)])
    monkeypatch.syspath_prepend(str(tmp_path))
    registry._loaded = False
    try:
        registry.ensure_loaded()  # does not raise
        registry.ensure_loaded()
        assert registry.get_provider("espn").key == "espn"
        with pytest.raises(KeyError):
            registry.get_provider("zz_bad")
    finally:
        for name in [n for n in sys.modules if n.startswith("src.providers.zz_")]:
            del sys.modules[name]
