"""Success criteria 2 and 3 (provenance half): two fixture providers, one internal identity (11-22)."""
import json
from datetime import datetime

import pytest
from sqlalchemy import func, select

from src.analytics import read, registry, store
from src.analytics.registry import MetricDefinition, SourceBinding
from src.linking import service
from src.linking.keys import resolve_internal
from src.linking.service import link_record
from src.models import AnalyticsValue, Game, Player, ProviderIdLink, ProviderLinkEvent
from tests import providers_fixture
from tests.providers_fixture import FixtureProviderA, FixtureProviderB
from tests.test_link_matchers import B, case, db, rec  # noqa: F401  (db fixture seeds the ESPN side)

NOW = datetime(2026, 1, 1, 12, 0, 0)
METRIC = "epa_per_play"
ENTITY = dict(sport="nfl", entity_type="player", entity_key="espn:P1", period_key="2025")


@pytest.fixture(autouse=True)
def _providers():
    restore = providers_fixture.install()
    yield
    restore()


def count(db, model):
    return db.scalar(select(func.count()).select_from(model))


def import_provider_a(db):
    a = FixtureProviderA()
    for r in a.records("players"):
        link_record(db, rec(r, "nba" if r["provider_key"] == "N1" else "nfl", provider="fixture_a"), now=NOW)
    for r in a.records("teams"):
        link_record(db, rec(r, "nfl", "team", provider="fixture_a"), now=NOW)
    for r in a.records("games"):
        link_record(db, rec(r, r["sport"], "game", provider="fixture_a"), now=NOW)
    db.commit()


def import_provider_b(db):
    for r in B["players"]:
        link_record(db, rec(r, "nba" if r["case"] == "b" else "nfl"), now=NOW)
    for r in B["teams"]:
        link_record(db, rec(r, "nfl", "team"), now=NOW)
    for r in B["games"]:
        link_record(db, rec(r, r["sport"], "game"), now=NOW)
    db.commit()


def link_for(db, provider, key, entity="player"):
    return db.scalar(select(ProviderIdLink).where(
        ProviderIdLink.provider == provider, ProviderIdLink.provider_key == key,
        ProviderIdLink.entity_type == entity))


def test_two_providers_map_to_same_entities_without_duplicates(db):
    players, games = count(db, Player), count(db, Game)
    import_provider_a(db)
    import_provider_b(db)
    assert (count(db, Player), count(db, Game)) == (players, games)
    a = resolve_internal(db, "fixture_a", "nfl", "player", "P1")
    b = resolve_internal(db, "fixture_b", "nfl", "player", "B-100")
    assert a.key == b.key == "espn:P1"
    g_a = resolve_internal(db, "fixture_a", "nfl", "game", "A-G1")
    g_b = resolve_internal(db, "fixture_b", "nfl", "game", "B-G1")
    assert g_a.key == g_b.key == "espn:G1"
    exact = link_for(db, "fixture_b", "B-200")
    assert (exact.status, exact.match_rule, exact.internal_key) == ("auto", "exact_profile", "espn:N1")


def test_ambiguous_mappings_remain_unresolved(db):
    import_provider_b(db)
    games = count(db, Game)
    for key in ("B-300", "B-400", "B-900"):
        link = link_for(db, "fixture_b", key)
        assert link.status == "quarantined" and link.internal_key is None, key
        assert resolve_internal(db, "fixture_b", "nfl", "player", key) is None
    h = link_for(db, "fixture_b", "B-G9", "game")
    assert h.status == "quarantined" and h.internal_key is None
    assert count(db, Game) == games  # provider-only game never creates a games row
    # second case-j key (B-1000) claims the same ESPN player as B-100: quarantined, never a second link
    j = link_for(db, "fixture_b", "B-1000")
    assert j.status == "quarantined" and j.internal_key is None
    autos = db.scalars(select(ProviderIdLink).where(
        ProviderIdLink.provider == "fixture_b", ProviderIdLink.internal_key == "espn:P1")).all()
    assert [l.provider_key for l in autos] == ["B-100"]


def test_manual_decision_survives_reimport_and_conflict_is_logged(db):
    first = link_record(db, rec(case("players", "e"), "nfl"), now=NOW).link
    assert first.status == "quarantined" and first.internal_key is None
    first.candidates_json = json.dumps([{"internal_key": "espn:P1", "matched_on": ["name"]}])
    db.flush()
    done = service.confirm_link(db, first.id, "espn:P1", actor_user_id=5, now=NOW)
    assert (done.status, done.internal_key, done.locked) == ("confirmed", "espn:P1", True)
    before = (done.status, done.internal_key, done.locked, done.decided_by)
    again = link_record(db, rec(case("players", "e"), "nfl"), now=NOW)
    assert again.outcome == "unchanged"
    changed = link_record(db, rec(B["reimport"][0], "nfl"), now=NOW)  # case f: conflicting evidence
    assert changed.outcome == "conflict" and changed.conflict_logged
    assert changed.link.id == done.id
    assert before == (done.status, done.internal_key, done.locked, done.decided_by)
    assert json.loads(done.conflict)["manual_internal_key"] == "espn:P1"
    events = db.scalars(select(ProviderLinkEvent).where(
        ProviderLinkEvent.link_id == done.id, ProviderLinkEvent.event == "conflict_logged")).all()
    assert len(events) == 1
    assert link_record(db, rec(B["reimport"][0], "nfl"), now=NOW).conflict_logged is False
    cleared = service.review_conflict(db, done.id, actor_user_id=9, now=NOW)
    assert cleared.conflict_reviewed_by == 9
    assert (cleared.status, cleared.internal_key, cleared.locked) == ("confirmed", "espn:P1", True)
    assert resolve_internal(db, "fixture_b", "nfl", "player", "B-500").key == "espn:P1"


def define(order, calc_version=1):
    bindings = {"fixture_a": SourceBinding("fixture_a", 10 ** 9),
                "fixture_b": SourceBinding("fixture_b", 10 ** 9)}
    registry._metrics.pop(METRIC, None)
    return registry.register_metric(MetricDefinition(
        key=METRIC, label="EPA per play", unit="pts", scope="season", entity_types=("player",),
        sports=("nfl",), sources=tuple(bindings[k] for k in order), calc_version=calc_version,
        definition_text="expected points added per play"))


def write_provider_metrics(db, version_value=None):
    """Resolve each provider's player key to the internal key and write its metric rows."""
    for provider in (FixtureProviderA(), FixtureProviderB()):
        for m in provider.metric_rows():
            ref = resolve_internal(db, provider.key, "nfl", "player", m["player_key"])
            assert ref is not None, (provider.key, m["player_key"])
            value = version_value if (version_value is not None and provider.key == "fixture_a") else m["value"]
            res = store.write_value(db, store.AnalyticsValueIn(
                metric_key=METRIC, source_key=provider.key, sport="nfl", entity_type="player",
                entity_key=ref.key, scope="season", period_key=str(m["season"]), value_num=value,
                sample_size=m["n"], source_as_of=datetime.fromisoformat(m["source_as_of"]),
                fetched_at=datetime.fromisoformat(m["fetched_at"]),
                available_at=datetime.fromisoformat(m["fetched_at"]), source_ref=f"{provider.key}:{m['player_key']}"))
            yield provider.key, res
    db.commit()


READ_NOW = datetime(2025, 12, 5)


def read_now(db):
    return read.read_metric(db, metric_key=METRIC, now=READ_NOW, **ENTITY)


def test_two_sources_keep_separate_provenance(db):
    import_provider_a(db)
    import_provider_b(db)
    define(("fixture_a", "fixture_b"))
    results = list(write_provider_metrics(db))
    assert [r.inserted for _, r in results] == [True, True]
    rows = db.scalars(select(AnalyticsValue).order_by(AnalyticsValue.source_key)).all()
    assert [r.source_key for r in rows] == ["fixture_a", "fixture_b"]
    assert {r.entity_key for r in rows} == {"espn:P1"}
    env = read_now(db)
    assert env["source"] == "fixture_a" and env["value"] == 0.10
    assert [a["source"] for a in env["alternatives"]] == ["fixture_b"]
    assert env["alternatives"][0]["value"] == 0.12
    # re-writing the same rows inserts nothing
    assert [r.inserted for _, r in write_provider_metrics(db)] == [False, False]
    assert count(db, AnalyticsValue) == 2
    # a corrected value inserts version 2; the older value is still visible for an earlier as_of
    corrected = list(write_provider_metrics(db, version_value=0.15))
    assert [(k, r.reason) for k, r in corrected] == [("fixture_a", "correction"), ("fixture_b", "unchanged")]
    latest = {r.source_key: r for r in store.latest_rows(db, metric_key=METRIC, **ENTITY, scope="season")}
    assert (latest["fixture_a"].version, latest["fixture_a"].value_num) == (2, 0.15)


def test_corrected_value_reconstructs_by_available_at(db):
    import_provider_a(db)
    define(("fixture_a", "fixture_b"))
    a = FixtureProviderA().metric_rows()[0]
    ref = resolve_internal(db, "fixture_a", "nfl", "player", "P1")

    def put(value, at):
        store.write_value(db, store.AnalyticsValueIn(
            metric_key=METRIC, source_key="fixture_a", sport="nfl", entity_type="player", entity_key=ref.key,
            scope="season", period_key="2025", value_num=value, sample_size=a["n"],
            fetched_at=at, available_at=at))
        db.commit()

    put(0.10, datetime(2025, 12, 2))
    put(0.15, datetime(2025, 12, 20))
    early = store.rows_as_of(db, metric_key=METRIC, as_of=datetime(2025, 12, 10), **ENTITY, scope="season")
    late = store.rows_as_of(db, metric_key=METRIC, as_of=datetime(2025, 12, 25), **ENTITY, scope="season")
    assert [(r.version, r.value_num) for r in early] == [(1, 0.10)]
    assert [(r.version, r.value_num) for r in late] == [(2, 0.15)]


def test_preferred_order_change_keeps_values(db):
    import_provider_a(db)
    import_provider_b(db)
    define(("fixture_a", "fixture_b"))
    list(write_provider_metrics(db))
    assert read_now(db)["source"] == "fixture_a"
    define(("fixture_b", "fixture_a"), calc_version=2)  # order-only bump: min_calc_version stays 1
    env = read_now(db)
    assert env["source"] == "fixture_b" and env["value"] == 0.12
    assert [a["source"] for a in env["alternatives"]] == ["fixture_a"]
    assert count(db, AnalyticsValue) == 2

