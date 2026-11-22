"""Shared helpers for admin API tests (11-19..11-21)."""
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from src.core.roles import grant_role
from src.models import User
from tests._pgdb import pg_engine
from tests._auth_helpers import make_session_token

HDR = {"X-Requested-With": "nfl-live"}


def make_engine_session():
    engine = pg_engine()
    return engine, sessionmaker(bind=engine, expire_on_commit=False)


def add_user(db, name, roles=(), active=True):
    user = User(username=name, email=f"{name}@example.com", display_name=name.title(),
                is_active=active)
    db.add(user)
    db.commit()
    for role in roles:
        grant_role(db, target_user_id=user.id, role=role, actor_user_id=None, source="cli")
    return user


def bearer(db, user):
    return {"Authorization": f"Bearer {make_session_token(db, user)}"}


def override_db(app, Session):
    from src.core.database import get_db

    def _get_db():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _get_db
    return get_db


def client_for(app):
    return TestClient(app)
