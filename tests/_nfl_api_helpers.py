"""Shared setup for the NFL analytics API tests (12-14, 12-15): a private app, no main.py mounts."""
from datetime import datetime

from fastapi import FastAPI
from fastapi.testclient import TestClient

import main
from src.analytics.nfl import queries as q
from src.config import settings
from tests._admin_helpers import make_engine_session, override_db

NOW = datetime(2026, 1, 10)


def build_app(*routers):
    """Private app with the production CSRF origin middleware and the given routers."""
    app = FastAPI()
    app.middleware("http")(main.csrf_origin_check)
    for router in routers:
        app.include_router(router)
    return app


def make_env(monkeypatch, *routers, clock_modules=()):
    """Returns (db, client, app). Bypass off; the clock of each module is pinned to NOW."""
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    for mod in clock_modules:
        monkeypatch.setattr(mod, "utcnow", lambda: NOW)
    _, Session = make_engine_session()
    app = build_app(*routers)
    override_db(app, Session)
    q.clear_cohort_cache()
    return Session(), TestClient(app), app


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
