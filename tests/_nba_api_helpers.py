"""Shared setup for the NBA analytics API tests (14-13): a private app, no main.py mounts.

The router is never mounted in main.py by this plan, so tests build a small FastAPI app that
includes it (plus the production CSRF origin middleware, like the NFL helpers). The app's get_db
is overridden to hand out the test's own Postgres session, so rows seeded with flush() are visible
to the request without a commit. Seeding functions are imported from the plan 10/11/12 tests.
"""
import itertools

from fastapi import FastAPI
from fastapi.testclient import TestClient

import main
from src.api import nba_analytics, nba_schemas
from src.config import settings
from src.core.database import get_db
from tests._admin_helpers import add_user, bearer
from tests.test_nba_extras import (  # noqa: F401  (re-exported for the tests)
    BOS_ESPN, BOS_NBA, MIA_NBA, TATUM_NBA, add_league, add_lineup, add_shots, link_player,
)
from tests.test_nba_read_player import SUBJECT, seed_league  # noqa: F401
from tests.test_nba_read_team import seed_team_games  # noqa: F401
from tests.test_nba_read_windows import NOW, SEASON, add_player, put_value  # noqa: F401

BASE = "/analytics/nba"
HDR = {"X-Requested-With": "nfl-live"}


def make_env(monkeypatch, db):
    """Returns (client, app). Dev bypass off (guests stay guests); the router clock is pinned to NOW."""
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    monkeypatch.setattr(nba_analytics, "utcnow", lambda: NOW)
    app = FastAPI()
    app.middleware("http")(main.csrf_origin_check)
    app.include_router(nba_analytics.router)

    def _get_db():
        yield db

    app.dependency_overrides[get_db] = _get_db
    return TestClient(app), app


def guest():
    return {}


_counter = itertools.count(1)


def user_headers(db, name=None, roles=()):
    """Bearer headers for a new user (a fresh name each call unless one is given)."""
    return bearer(db, add_user(db, name or f"nbau{next(_counter)}", roles))


def analyst_headers(db, name=None):
    return user_headers(db, name or f"nbaanalyst{next(_counter)}", ["analyst"])


def all_keys(obj, acc=None):
    """Every dict key anywhere in a JSON value."""
    acc = set() if acc is None else acc
    if isinstance(obj, dict):
        for k, v in obj.items():
            acc.add(k)
            all_keys(v, acc)
    elif isinstance(obj, list):
        for v in obj:
            all_keys(v, acc)
    return acc


def all_sources(obj, acc=None):
    """Every value of a 'source' key anywhere in a JSON value."""
    acc = set() if acc is None else acc
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "source":
                acc.add(v)
            all_sources(v, acc)
    elif isinstance(obj, list):
        for v in obj:
            all_sources(v, acc)
    return acc


def schema_keys():
    """Every JSON key the response models can emit (field names plus aliases)."""
    keys = set()
    for model in vars(nba_schemas).values():
        fields = getattr(model, "model_fields", None)
        if fields is None or not hasattr(model, "model_config"):
            continue
        for name, info in fields.items():
            keys.add(info.alias or name)
    return keys


def seed_player_with_nba_stats(db):
    """The eight-guard league plus on/off, a lineup source, shots and a league zone for player 205."""
    seed_league(db)
    link_player(db, TATUM_NBA, SUBJECT)
    for metric, value in (("onoff_on", 4.5), ("onoff_off", -2.0), ("onoff_diff", 6.5)):
        put_value(db, metric, "nba_stats", SUBJECT, value, 1300, period=f"{SEASON}:T{BOS_NBA}")
    add_shots(db, TATUM_NBA, "Above the Break 3", 40, 60, team=BOS_NBA)
    add_shots(db, TATUM_NBA, "Mid-Range", 10, 40, team=BOS_NBA, start=1000)
    add_league(db, "Above the Break 3", 1000, 350)
    add_league(db, "Mid-Range", 1000, 410)
    # the lineups sit on Miami so the Celtics team page is unaffected by them
    add_lineup(db, "P1", 120.0, team=MIA_NBA, ids=[TATUM_NBA, "a", "b", "c", "d"], net=6.0)
    add_lineup(db, "P2", 80.0, team=MIA_NBA, ids=[TATUM_NBA, "e", "f", "g", "h"], net=2.0)
    add_lineup(db, "NOT_HIM", 300.0, team=MIA_NBA, ids=["q", "r", "s", "t", "u"])
    db.flush()
