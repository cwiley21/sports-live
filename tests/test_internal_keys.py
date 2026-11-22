"""Typed internal keys and the single read-only resolver."""
import pytest
from sqlalchemy import event, text
from sqlalchemy.orm import sessionmaker

from src.linking.keys import InternalRef, canon_key, espn_key, parse_internal_key, resolve_internal
from src.models import ProviderIdLink
from tests._pgdb import pg_engine


@pytest.fixture
def db():
    engine = pg_engine()
    s = sessionmaker(bind=engine, expire_on_commit=False)()
    yield s
    s.close()


def _link(db, status, key="B-1", internal="espn:P1", sport="nfl", entity="player", provider="fixture_b"):
    db.add(ProviderIdLink(provider=provider, sport=sport, entity_type=entity, provider_key=key,
                          internal_key=internal, status=status, match_rule="crosswalk_id"))
    db.commit()


def test_typed_keys_round_trip():
    assert espn_key("123") == "espn:123"
    assert canon_key(7) == "canon:7"
    assert parse_internal_key("espn:123") == ("espn", "123")
    assert parse_internal_key(canon_key(7)) == ("canon", "7")


@pytest.mark.parametrize("bad", ["foo:1", "espn:", ":1", "espn:1:2", "espn", "", None, 5])
def test_malformed_keys_rejected(bad):
    with pytest.raises(ValueError):
        parse_internal_key(bad)


def test_espn_provider_needs_no_link(db):
    ref = resolve_internal(db, "espn", "nfl", "player", "P9")
    assert ref == InternalRef("espn", "P9", "espn:P9")


@pytest.mark.parametrize("status", ["auto", "confirmed", "created"])
def test_decided_links_resolve(db, status):
    _link(db, status, internal="canon:4")
    assert resolve_internal(db, "fixture_b", "nfl", "player", "B-1") == InternalRef("canon", "4", "canon:4")


def test_only_decided_links_resolve(db):
    _link(db, "quarantined", key="Q", internal=None)
    _link(db, "rejected", key="R", internal="espn:P1")
    assert resolve_internal(db, "fixture_b", "nfl", "player", "Q") is None
    assert resolve_internal(db, "fixture_b", "nfl", "player", "R") is None
    assert resolve_internal(db, "fixture_b", "nfl", "player", "unknown") is None


def test_resolver_scoped_by_sport_and_type(db):
    _link(db, "auto")
    assert resolve_internal(db, "fixture_b", "nfl", "player", "B-1") is not None
    assert resolve_internal(db, "fixture_b", "nba", "player", "B-1") is None
    assert resolve_internal(db, "fixture_b", "nfl", "team", "B-1") is None
    assert resolve_internal(db, "other", "nfl", "player", "B-1") is None


def test_resolver_is_read_only(db):
    _link(db, "auto")
    statements = []

    @event.listens_for(db.get_bind(), "before_cursor_execute")
    def capture(conn, cursor, statement, *a):
        statements.append(statement.lstrip().upper())

    try:
        resolve_internal(db, "fixture_b", "nfl", "player", "B-1")
        resolve_internal(db, "fixture_b", "nfl", "player", "nope")
        resolve_internal(db, "espn", "nfl", "player", "P1")
        assert statements and all(s.startswith("SELECT") for s in statements)
        assert db.execute(text("SELECT count(*) FROM provider_id_links")).scalar() == 1
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", capture)
