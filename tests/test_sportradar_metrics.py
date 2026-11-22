"""Sportradar NBA metric catalog and registration (13-07)."""
import json
import re
from pathlib import Path

import pytest

from src.analytics import registry
from src.analytics.metrics import nba_sportradar
from src.analytics.metrics.nba_sportradar_catalog import CATALOG, period_key_for
from src.providers.sportradar.parse import parse_team_statistics

FIXTURE = Path(__file__).parent / "fixtures" / "sportradar" / "team_statistics_1.json"


@pytest.fixture
def reg():
    state = registry.snapshot_state()
    registry._metrics.clear()
    registry._loaded = True
    nba_sportradar.register()
    yield registry
    registry.restore_state(state)


def test_all_registered_with_expected_shape(reg):
    assert len(CATALOG) == 29
    for key, entry in CATALOG.items():
        m = reg.get_metric(key)
        assert m.scope == "season" and m.sports == ("nba",)
        assert m.entity_types == (entry.entity,)
        assert m.calc_version == 1 and m.definition_text.strip()
        assert m.min_sample == entry.min_sample
        names = tuple(b.source_key for b in m.sources)
        # Phase 14 (14-03) owns the exact tuples in tests/test_nba_registry.py; here Sportradar stays first
        # and a derived-capable catalog key keeps derived as its last binding (nba_stats may sit between, and
        # team ratings and possessions gain derived).
        assert names[0] == "sportradar"
        assert "derived" in names or not entry.derived  # a few non-derived keys gain derived in Phase 14
        assert set(names) <= {"sportradar", "nba_stats", "derived"}
        sr = m.sources[0]
        assert sr.stale_after_seconds == 864000 and sr.freshness_job_type == "sportradar_check"
        if "derived" in names:
            assert m.sources[-1].stale_after_seconds == 345600


def test_register_twice_is_idempotent(reg):
    before = len(reg.all_metrics())
    nba_sportradar.register()
    assert len(reg.all_metrics()) == before
    assert all(key in {m.key for m in reg.all_metrics()} for key in CATALOG) and len(CATALOG) == 29


def test_key_rules():
    prefixes = tuple(p + "_" for p in registry.KNOWN_SOURCE_PREFIXES)
    for key in CATALOG:
        assert not key.startswith(prefixes)
        assert key != "pace"
        assert re.match(r"^[a-z][a-z0-9_]*$", key) and len(key) <= 80


def test_definitions_avoid_banned_words():
    for entry in CATALOG.values():
        assert not re.search(r"\b(expected|projected|should)\b", entry.definition, re.I), entry.key


def test_catalog_fields_exist_in_fixture():
    parsed = parse_team_statistics(json.loads(FIXTURE.read_text(encoding="utf-8")))
    for key, e in CATALOG.items():
        blocks = parsed["players"] if e.group == "player" else [parsed["own" if e.group == "own" else "opponents"]]
        assert any(e.field in (b.get(e.section) or {}) for b in blocks), key
        assert any(
            e.field in (b.get(e.section) or {}) and e.sample_field in (b.get("total") or {})
            for b in blocks
        ), key


def test_period_key_for():
    assert period_key_for(2025, "REG") == "2025"
    for t in ("PST", "PIT", "IST", "PRE"):
        assert period_key_for(2025, t) == f"2025:{t}"
    with pytest.raises(ValueError):
        period_key_for(2025, "XXX")
