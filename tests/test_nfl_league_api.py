"""NFL league payload (19-01): build_league over seeded team rollups."""
import pytest

from src.analytics.nfl import team_queries as tq
from src.models import NflverseTeamGame
from tests.test_nflverse_team_queries import CODES, assets, db, def_epa, off_epa, seed  # noqa: F401


def _set_epa(db, team, side, epa, max_week=None):
    for g in db.query(NflverseTeamGame).filter_by(team=team, side=side):
        if max_week is None or g.week <= max_week:
            g.sum_epa = epa * 60


def test_rank_direction_and_net(db):
    codes = CODES[:4]
    seed(db, codes=codes)
    assets(db)
    db.commit()
    out = tq.build_league(db, 2025, "REG", "season")
    assert out["sport"] == "nfl" and out["season"] == 2025 and out["rank_of"] == 4
    by = {t["abbr"]: t for t in out["teams"]}
    best = by[codes[3]]
    assert best["off_rank"] == 1 and best["def_rank"] == 1 and best["net_rank"] == 1
    assert by[codes[0]]["off_rank"] == 4 and by[codes[0]]["def_rank"] == 4
    for i, c in enumerate(codes):
        assert by[c]["net"] == pytest.approx(off_epa(i) - def_epa(i))
    assert [t["abbr"] for t in out["teams"]] == [codes[3], codes[2], codes[1], codes[0]]


def test_net_ties_share_rank(db):
    codes = CODES[:3]
    seed(db, codes=codes)
    assets(db)
    _set_epa(db, codes[1], "off", off_epa(2))
    _set_epa(db, codes[1], "def", def_epa(2))
    db.commit()
    out = tq.build_league(db, 2025, "REG", "season")
    ranks = {t["abbr"]: t["net_rank"] for t in out["teams"]}
    assert ranks[codes[2]] == 1 and ranks[codes[1]] == 1 and ranks[codes[0]] == 3


def test_l5_differs_from_season(db):
    codes = CODES[:3]
    seed(db, codes=codes, games=8)
    assets(db)
    _set_epa(db, codes[0], "off", 0.5, max_week=3)  # early games only, outside the last five
    _set_epa(db, codes[0], "def", 0.5, max_week=3)
    db.commit()
    season = {t["abbr"]: t for t in tq.build_league(db, 2025, "REG", "season")["teams"]}
    l5 = tq.build_league(db, 2025, "REG", "l5")
    assert l5["window"] == "l5"
    l5 = {t["abbr"]: t for t in l5["teams"]}
    assert season[codes[0]]["off_value"] != pytest.approx(l5[codes[0]]["off_value"])
    assert l5[codes[0]]["off_value"] == pytest.approx(off_epa(0))
    assert l5[codes[0]]["games"] == 5 and season[codes[0]]["games"] == 8


def test_early_sample_flag(db):
    seed(db, codes=[CODES[0]], games=2)
    seed(db, codes=[CODES[1]], games=3)
    seed(db, codes=[CODES[2]], games=8)
    assets(db)
    db.commit()
    by = {t["abbr"]: t for t in tq.build_league(db, 2025, "REG", "season")["teams"]}
    assert by[CODES[0]]["early_sample"] is True and by[CODES[0]]["games"] == 2
    assert by[CODES[1]]["early_sample"] is False
    assert len(by) == 3


def test_missing_defense_listed_with_null_net(db):
    codes = CODES[:3]
    seed(db, codes=codes)
    assets(db)
    db.query(NflverseTeamGame).filter_by(team=codes[0], side="def").delete()
    db.commit()
    out = tq.build_league(db, 2025, "REG", "season")
    by = {t["abbr"]: t for t in out["teams"]}
    assert by[codes[0]]["net"] is None and by[codes[0]]["net_rank"] is None
    assert by[codes[0]]["off_value"] is not None
    assert out["teams"][-1]["abbr"] == codes[0]  # None net sorts last


def test_season_resolution_and_empty(db):
    assert tq.build_league(db, None, "REG", "season")["teams"] == []
    empty = tq.build_league(db, None, "REG", "season")
    assert empty["season"] is None and empty["rank_of"] == 0 and empty["windows"] == []
    seed(db, season=2024, codes=CODES[:2])
    seed(db, season=2025, codes=CODES[:3])
    assets(db, season=2025)
    db.commit()
    assert tq.build_league(db, None, "REG", "season")["season"] == 2025
    assert tq.build_league(db, None, "POST", "season")["season"] is None


# ------------------------------------------------------------------ route
from src.api import nfl_players, nfl_teams  # noqa: E402
from tests._nfl_api_helpers import make_env  # noqa: E402
from tests.test_nflverse_team_queries import assets as team_assets, seed as team_seed  # noqa: E402

URL = "/analytics/nfl/league"
TEAM_KEYS = {"id", "abbr", "team", "off_value", "def_value", "off_rank", "def_rank", "n", "source_as_of",
             "games", "early_sample", "net", "net_rank"}


@pytest.fixture
def env(monkeypatch):
    db, client, _ = make_env(monkeypatch, nfl_teams.router, clock_modules=(nfl_players, nfl_teams))
    yield db, client
    db.close()


def _seeded(db):
    team_seed(db)
    team_assets(db)
    db.commit()


def test_route_contract_and_cache(env):
    db, client = env
    _seeded(db)
    r = client.get(URL, params={"season": 2025})
    assert r.status_code == 200
    body = r.json()
    assert body["sport"] == "nfl" and len(body["teams"]) == 32 and body["rank_of"] == 32
    assert all(isinstance(t[k], int) for t in body["teams"] for k in ("off_rank", "def_rank", "net_rank"))
    assert r.headers["Cache-Control"] == "public, max-age=300"
    assert "set-cookie" not in r.headers
    assert set(body["teams"][0]) == TEAM_KEYS


def test_route_param_validation(env):
    db, client = env
    _seeded(db)
    assert client.get(URL, params={"window": "l5"}).status_code == 200
    assert client.get(URL, params={"window": "bogus"}).status_code == 422
    assert client.get(URL, params={"season": 1900}).status_code == 422


def test_route_empty(env):
    _, client = env
    r = client.get(URL)
    assert r.status_code == 200
    assert r.json()["teams"] == [] and r.json()["season"] is None
