"""Phase 31 ID-04: nflverse ESPN-id seed, week-change trigger, gated registration."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

import main
from src.config import settings
from src.config.settings import Settings
from src.linking import seed
from src.linking.matcher import match_game
from src.linking.records import ProviderRecord
from src.models import Game, NflverseGame, ProviderIdLink

NOW = datetime(2099, 9, 10, 12, 0)
KICK1 = datetime(2099, 9, 14, 17, 0)
KICK2 = KICK1 + timedelta(days=7)
KICK3 = KICK1 + timedelta(days=14)


def _ng(gid, week, kick, espn, home="LA", away="SEA"):
    return NflverseGame(game_id=gid, season=2099, season_type="REG", week=week, gameday=kick,
                        kickoff_utc=kick.replace(tzinfo=timezone.utc), home_team=home,
                        away_team=away, espn=espn)


def _anchor_game():
    # app history anchor so the season scope guard (>= first app season) passes
    return Game(espn_id="ANCHOR", sport="nfl", season=2099, season_type=2, week=1, game_date=KICK1,
                home_team_id="14", home_team_abbr="LAR", away_team_id="26", away_team_abbr="SEA")


@pytest.fixture(autouse=True)
def _reset_week():
    seed._last_seeded_week = None
    yield
    seed._last_seeded_week = None


def _links(db):
    return list(db.execute(select(ProviderIdLink).where(
        ProviderIdLink.provider == "nflverse", ProviderIdLink.entity_type == "game")).scalars())


def test_seed_links_current_and_next_week(lab_db):
    lab_db.add_all([_anchor_game(), _ng("2099_01_SEA_LA", 1, KICK1, "ANCHOR"),
                    _ng("2099_02_SEA_LA", 2, KICK2, "N2"), _ng("2099_03_SEA_LA", 3, KICK3, "N3")])
    lab_db.flush()
    out = seed.seed_nfl_weeks(lab_db, NOW)
    keys = {link.provider_key: link for link in _links(lab_db)}
    assert set(keys) == {"2099_01_SEA_LA", "2099_02_SEA_LA"}  # week 3 is beyond next week
    assert out["linked"] == 1  # only the game that exists in Game links automatically
    assert keys["2099_01_SEA_LA"].internal_key == "espn:ANCHOR"
    assert keys["2099_01_SEA_LA"].status == "auto"


def test_seed_quarantines_duplicate_espn(lab_db):
    lab_db.add_all([_anchor_game(), _ng("2099_01_SEA_LA", 1, KICK1, "ANCHOR"),
                    _ng("2099_01_B", 1, KICK1, "ANCHOR", home="SEA", away="LA")])
    lab_db.flush()
    out = seed.seed_nfl_weeks(lab_db, NOW)
    assert out["duplicate_espn"] == 2 and out["linked"] == 0
    assert all(link.status == "quarantined" and link.internal_key is None for link in _links(lab_db))


def test_seed_and_identity_agree_on_duplicate_espn(lab_db):
    """WR-05: both jobs apply the shared duplicate rule, so links no longer flip between runs."""
    from src.nflverse import identity

    lab_db.add_all([_anchor_game(), _ng("2099_01_SEA_LA", 1, KICK1, "ANCHOR"),
                    _ng("2099_01_B", 1, KICK1, "ANCHOR", home="SEA", away="LA")])
    lab_db.flush()
    for _ in range(2):
        seed.seed_nfl_weeks(lab_db, NOW)
        lab_db.flush()
        assert all(link.status == "quarantined" for link in _links(lab_db))
        identity._link_games(lab_db, 2099, NOW, identity.IdentityReport())
        lab_db.flush()
        assert all(link.status == "quarantined" and link.internal_key is None
                   for link in _links(lab_db))


def test_seed_counts_no_espn(lab_db):
    lab_db.add_all([_anchor_game(), _ng("2099_01_SEA_LA", 1, KICK1, None)])
    lab_db.flush()
    assert seed.seed_nfl_weeks(lab_db, NOW)["no_espn"] == 1


def test_seed_writes_no_game_rows(lab_db):
    lab_db.add_all([_anchor_game(), _ng("2099_01_SEA_LA", 1, KICK1, "N1")])
    lab_db.flush()
    before = lab_db.scalar(select(func.count()).select_from(Game))
    seed.seed_nfl_weeks(lab_db, NOW)
    assert lab_db.scalar(select(func.count()).select_from(Game)) == before


def test_seed_gated_off_by_default():
    assert Settings.model_fields["id_map_seed_enabled"].default is False


def test_outage_new_game_matched(lab_db):
    # a new game with no Game row: ESPN is unreachable (network blocked), nflverse supplies the id
    lab_db.add_all([_anchor_game(), _ng("2099_02_SEA_LA", 2, KICK2, "NEW1")])
    lab_db.flush()
    seed.seed_nfl_weeks(lab_db, NOW)
    rec = ProviderRecord("fake_fallback", "nfl", "game", "FB-9", extra={
        "season": 2099, "season_type": "REG", "week": 2, "kickoff_utc": KICK2.isoformat(),
        "home_team_key": "LAR", "away_team_key": "SEA"})
    out = match_game(lab_db, rec)
    assert (out.kind, out.internal_key) == ("auto", "espn:NEW1")


def test_week_change_triggers_seed(lab_db):
    lab_db.add_all([_anchor_game(), _ng("2099_01_SEA_LA", 1, KICK1, "ANCHOR"),
                    _ng("2099_02_SEA_LA", 2, KICK2, "N2")])
    lab_db.flush()
    assert seed.week_changed_run(lab_db, NOW) is not None
    assert seed._last_seeded_week == (2099, "REG", 1)
    later = KICK1 + timedelta(days=5)  # week 1 now played out of window
    lab_db.query(NflverseGame).filter_by(week=1).update({"home_score": 20})
    assert seed.week_changed_run(lab_db, later) is not None
    assert seed._last_seeded_week == (2099, "REG", 2)


def test_week_unchanged_skips_seed(lab_db):
    lab_db.add_all([_anchor_game(), _ng("2099_01_SEA_LA", 1, KICK1, "ANCHOR")])
    lab_db.flush()
    assert seed.week_changed_run(lab_db, NOW) is not None
    assert seed.week_changed_run(lab_db, NOW + timedelta(hours=1)) is None


class FakeSched:
    def __init__(self):
        self.jobs = {}

    def add_job(self, fn, trigger, id=None, **kw):
        self.jobs[id] = (fn, trigger, kw)


def test_seed_job_registered_only_when_enabled(monkeypatch):
    s = FakeSched()
    monkeypatch.setattr(settings, "id_map_seed_enabled", False)
    main._register_core_jobs(s)
    assert not [j for j in s.jobs if j.startswith("id_map")]


def test_week_check_job_registered_only_when_enabled(monkeypatch):
    monkeypatch.setattr(settings, "id_map_seed_enabled", True)
    s = FakeSched()
    main._register_core_jobs(s)
    assert {"id_map_seed", "id_map_week_check"} <= set(s.jobs)
    assert s.jobs["id_map_seed"][1] == "cron" and s.jobs["id_map_week_check"][1] == "interval"


def test_enqueue_noop_when_disabled(monkeypatch):
    monkeypatch.setattr(settings, "id_map_seed_enabled", False)
    import src.core.database as database

    def boom():
        raise AssertionError("session opened while disabled")

    monkeypatch.setattr(database, "SessionLocal", boom)
    assert main._enqueue_id_map_seed() is None
    assert main._id_map_week_check() is None


def test_week_not_marked_seeded_when_commit_fails(lab_db):
    """WR-06: a failed commit leaves the week unseeded so the next check retries it."""
    def failing_commit():
        raise RuntimeError("commit failed")

    lab_db.add_all([_anchor_game(), _ng("2099_01_SEA_LA", 1, KICK1, "ANCHOR")])
    lab_db.flush()
    with pytest.raises(RuntimeError):
        seed.week_changed_run(lab_db, NOW, commit=failing_commit)
    assert seed._last_seeded_week is None
