"""NBA pins service (src/nba_analytics/pins.py) on the throwaway Postgres database. No network."""
import pytest
from sqlalchemy import select

from src.analytics import registry
from src.models import User, UserPinnedMetric
from src.nba_analytics import pins


def make_user(db, name):
    user = User(username=name, email=f"{name}@example.com", display_name=name.title(), is_active=True)
    db.add(user)
    db.flush()
    return user


def rows(db, user, sport="nba", scope=None):
    stmt = select(UserPinnedMetric).where(UserPinnedMetric.user_id == user.id, UserPinnedMetric.sport == sport)
    if scope:
        stmt = stmt.where(UserPinnedMetric.scope == scope)
    return list(db.execute(stmt.order_by(UserPinnedMetric.scope, UserPinnedMetric.position)).scalars())


def code_of(fn, *args):
    with pytest.raises(pins.PinError) as info:
        fn(*args)
    return info.value.code


def test_constants_and_pinnable_sets_exist_in_the_nba_registry():
    assert pins.MAX_PINS == 8
    nba = {m.key: m for m in registry.all_metrics() if "nba" in m.sports}
    for key in pins.PINNABLE_PLAYER:
        assert key in nba and "player" in nba[key].entity_types
    for key in pins.PINNABLE_TEAM:
        assert key in nba and "team" in nba[key].entity_types
    assert "onoff_diff" not in pins.PINNABLE_PLAYER
    assert not pins.PINNABLE_PLAYER & pins.PINNABLE_TEAM


def test_guest_reads_empty_and_cannot_write(pg_session):
    db = pg_session
    assert pins.pinned_keys_for(db, None, "player") == []
    assert pins.pinned_keys_for(db, None, "team") == []
    assert code_of(pins.replace_pins, db, None, "player", ["ts_pct"]) == "unauthenticated"


def test_replace_keeps_input_order_and_positions(pg_session):
    db = pg_session
    user = make_user(db, "nbaa")
    assert pins.replace_pins(db, user, "player", ["usage_pct", "ts_pct", "tov_rate"]) == [
        "usage_pct", "ts_pct", "tov_rate"]
    assert [(r.metric_key, r.position, r.sport, r.scope) for r in rows(db, user)] == [
        ("usage_pct", 0, "nba", "player"), ("ts_pct", 1, "nba", "player"), ("tov_rate", 2, "nba", "player")]
    # a full replace, not a merge
    assert pins.replace_pins(db, user, "player", ["efg_pct"]) == ["efg_pct"]
    assert pins.pinned_keys_for(db, user, "player") == ["efg_pct"]
    assert pins.replace_pins(db, user, "player", []) == []
    assert rows(db, user) == []


def test_replace_is_idempotent_and_scopes_are_separate(pg_session):
    db = pg_session
    user = make_user(db, "nbab")
    for _ in range(2):
        pins.replace_pins(db, user, "player", ["ts_pct", "efg_pct"])
    assert pins.pinned_keys_for(db, user, "player") == ["ts_pct", "efg_pct"]
    pins.replace_pins(db, user, "team", ["team_net_rating", "pace"])
    assert pins.pinned_keys_for(db, user, "team") == ["team_net_rating", "pace"]
    pins.replace_pins(db, user, "team", ["team_off_rating"])
    assert pins.pinned_keys_for(db, user, "player") == ["ts_pct", "efg_pct"]  # other scope untouched


def test_nfl_pins_are_preserved_and_never_returned(pg_session):
    db = pg_session
    user = make_user(db, "nbac")
    db.add(UserPinnedMetric(user_id=user.id, sport="nfl", scope="player", metric_key="cpoe", position=0))
    db.flush()
    assert pins.pinned_keys_for(db, user, "player") == []
    pins.replace_pins(db, user, "player", ["ts_pct"])
    assert pins.pinned_keys_for(db, user, "player") == ["ts_pct"]
    assert [r.metric_key for r in rows(db, user, sport="nfl")] == ["cpoe"]
    pins.replace_pins(db, user, "player", [])
    assert [r.metric_key for r in rows(db, user, sport="nfl")] == ["cpoe"]


def test_users_are_isolated(pg_session):
    db = pg_session
    a, b = make_user(db, "nbad"), make_user(db, "nbae")
    pins.replace_pins(db, a, "player", ["ts_pct"])
    pins.replace_pins(db, b, "player", ["tov_rate"])
    assert pins.pinned_keys_for(db, a, "player") == ["ts_pct"]
    assert pins.pinned_keys_for(db, b, "player") == ["tov_rate"]


def test_validation_accepts_the_documented_keys():
    assert pins.validate_pins(["ts_pct"], "player") == ["ts_pct"]
    assert pins.validate_pins(["team_net_rating"], "team") == ["team_net_rating"]
    assert pins.validate_pins(sorted(pins.PINNABLE_PLAYER), "player")
    assert pins.validate_pins(sorted(pins.PINNABLE_TEAM), "team")  # exactly 8 is allowed
    assert pins.validate_pins([], "player") == []


def test_validation_rejections():
    assert code_of(pins.validate_pins, ["ts_pct", "ts_pct"], "player") == "duplicate_metric_key"
    assert code_of(pins.validate_pins, ["not_a_metric"], "player") == "unknown_metric_key"
    assert code_of(pins.validate_pins, ["cpoe"], "player") == "unknown_metric_key"            # an NFL key
    assert code_of(pins.validate_pins, ["team_net_rating"], "player") == "metric_scope_mismatch"
    assert code_of(pins.validate_pins, ["ts_pct"], "team") == "metric_scope_mismatch"
    assert code_of(pins.validate_pins, ["onoff_diff"], "player") == "unknown_metric_key"      # not pinnable
    assert code_of(pins.validate_pins, ["zone_fg_mid_range"], "team") == "unknown_metric_key"
    assert code_of(pins.validate_pins, [f"k{i}" for i in range(9)], "player") == "too_many_pins"
    assert code_of(pins.validate_pins, ["ts_pct"], "league") == "invalid_scope"
    assert code_of(pins.validate_pins, [None], "player") == "unknown_metric_key"
    assert code_of(pins.validate_pins, "ts_pct", "player") == "unknown_metric_key"
    assert code_of(pins.validate_pins, ["ts_pct'; DROP TABLE users;--"], "player") == "unknown_metric_key"


def test_a_rejected_replace_leaves_the_old_pins(pg_session):
    db = pg_session
    user = make_user(db, "nbaf")
    pins.replace_pins(db, user, "player", ["ts_pct", "efg_pct"])
    assert code_of(pins.replace_pins, db, user, "player", ["ts_pct", "team_net_rating"]) == "metric_scope_mismatch"
    assert pins.pinned_keys_for(db, user, "player") == ["ts_pct", "efg_pct"]
    assert code_of(pins.replace_pins, db, user, "player", ["bogus"]) == "unknown_metric_key"
    assert pins.pinned_keys_for(db, user, "player") == ["ts_pct", "efg_pct"]
    with pytest.raises(pins.PinError):
        pins.pinned_keys_for(db, user, "league")
