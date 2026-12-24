"""Phase 31 review path: CLI list/confirm/reject plus the admin queue showing quarantined games."""
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

import main
from src.config import settings
from src.core import database
from src.linking import review_cli
from src.linking.records import ProviderRecord
from src.linking.service import link_record
from src.models import Game, ProviderIdLink, ProviderLinkEvent
from tests._admin_helpers import HDR, add_user, bearer, override_db
from tests.test_link_matchers import db  # noqa: F401  (seeded db fixture)

KICK = datetime(2097, 9, 14, 17, 0)


def _game(espn):
    return Game(espn_id=espn, sport="nfl", season=2097, season_type=2, week=1, game_date=KICK,
                home_team_id="14", home_team_abbr="LAR", away_team_id="26", away_team_abbr="SEA")


def _rec(key):
    return ProviderRecord("fake_fallback", "nfl", "game", key, extra={
        "season": 2097, "season_type": "REG", "week": 1, "kickoff_utc": KICK.isoformat(),
        "home_team_key": "LAR", "away_team_key": "SEA"})


@pytest.fixture
def cli(db, monkeypatch):  # noqa: F811
    db.add_all([_game("9701"), _game("9702")])
    db.commit()
    monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=db.get_bind(), expire_on_commit=False))
    return db


def _quarantined(db, key="FB-A"):
    link = link_record(db, _rec(key)).link
    assert link.status == "quarantined"
    db.commit()
    return link


def _status(db, link_id):
    db.expire_all()
    return db.get(ProviderIdLink, link_id).status


def test_list_shows_quarantined_game(cli, capsys):
    link = _quarantined(cli)
    assert review_cli.main(["list", "--entity-type", "game"]) == 0
    out = capsys.readouterr().out
    assert str(link.id) in out and "FB-A" in out and "ambiguous_schedule_match" in out
    assert "espn:9701" in out and "espn:9702" in out
    review_cli.main(["list", "--entity-type", "team"])
    assert "FB-A" not in capsys.readouterr().out


def test_admin_queue_shows_quarantined_game(cli, monkeypatch):
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    admin = add_user(cli, "boss", ["admin"])
    get_db = override_db(main.app, sessionmaker(bind=cli.get_bind(), expire_on_commit=False))
    try:
        link = _quarantined(cli)
        body = TestClient(main.app).get("/admin/links", params={"status": "quarantined"},
                                        headers={**HDR, **bearer(cli, admin)}).json()
        assert link.id in [i["id"] for i in body["items"]]
        assert [i["entity_type"] for i in body["items"] if i["id"] == link.id] == ["game"]
    finally:
        main.app.dependency_overrides.pop(get_db, None)


def test_confirm_writes_event(cli):
    link = _quarantined(cli)
    assert review_cli.main(["confirm", str(link.id), "--key", "espn:9701"]) == 0
    assert _status(cli, link.id) == "confirmed"
    events = cli.scalars(select(ProviderLinkEvent.event).where(ProviderLinkEvent.link_id == link.id)).all()
    assert "confirmed" in events


def test_reject(cli):
    link = _quarantined(cli)
    assert review_cli.main(["reject", str(link.id)]) == 0
    assert _status(cli, link.id) == "rejected"


@pytest.mark.parametrize("key", ["9701", "ESPN:R1", "espn:", "espn:12x", "espn:" + "1" * 80])
def test_invalid_key_exit_2_and_no_change(cli, key):
    link = _quarantined(cli)
    before = cli.scalar(select(func.count()).select_from(ProviderLinkEvent))
    assert review_cli.main(["confirm", str(link.id), "--key", key]) == 2
    assert _status(cli, link.id) == "quarantined"
    assert cli.scalar(select(func.count()).select_from(ProviderLinkEvent)) == before


def test_non_integer_link_id_exit_2(cli):
    assert review_cli.main(["reject", "abc"]) == 2


def test_missing_command_exit_2(cli):
    assert review_cli.main([]) == 2


def test_target_occupied_exit_1(cli, capsys):
    first, second = _quarantined(cli, "FB-A"), _quarantined(cli, "FB-B")
    assert review_cli.main(["confirm", str(first.id), "--key", "espn:9701"]) == 0
    assert review_cli.main(["confirm", str(second.id), "--key", "espn:9701"]) == 1
    assert _status(cli, second.id) == "quarantined"
    assert "target_occupied" in capsys.readouterr().err


def test_help_lists_commands(capsys):
    assert review_cli.main(["--help"]) == 0
    out = capsys.readouterr().out
    assert all(c in out for c in ("list", "confirm", "reject"))
