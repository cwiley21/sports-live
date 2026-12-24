"""ESPN play-by-play shots to nba_shot: transform, parser, gated ingest. Fixture only, no network."""
import copy
import json
import math
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import select

from src.config.settings import Settings
from src.models import Player
from src.nba_analytics import espn_shots as es
from src.nba_analytics import read_extras as rx
from src.nba_analytics.models import NbaShot

FIX = Path(__file__).parent / "fixtures" / "espn_nba" / "pbp_shots.json"
NOW = datetime(2026, 3, 11)


@pytest.fixture
def summary():
    return json.loads(FIX.read_text())


def test_transform_basket_and_corner():
    assert es.espn_to_loc(25, 0) == (0, 0)
    assert es.espn_to_loc(47, 10) == (220, 100)
    assert es.espn_to_loc(3, 5)[0] == -220


@pytest.mark.parametrize("bad", [(-214748340, -214748365), (None, 3), ("a", 1)])
def test_transform_skips_sentinels(bad):
    assert es.espn_to_loc(*bad) is None


def test_setting_defaults_off():
    assert Settings.model_fields["nba_espn_shots_enabled"].default is False


def test_parse_rows(summary):
    rows = es.parse_espn_shots(summary)
    assert rows and all(r["kind"] == "shot" for r in rows)
    assert not any("Free Throw" in str(r) for r in rows)
    for r in rows:
        assert r["nba_player_id"].startswith("espn:") and r["game_id"] == "espn:401810791"
        assert abs(math.hypot(r["loc_x"], r["loc_y"]) / 10 - r["distance_ft"]) <= 0.1
        assert r["shot_type"] in ("2PT", "3PT") and isinstance(r["made"], bool)
        if r["shot_type"] == "3PT" and r["distance_ft"] < 24:
            assert abs(r["loc_x"]) >= 220          # corner three
    assert {r["made"] for r in rows} == {True, False}
    assert {r["shot_type"] for r in rows} == {"2PT", "3PT"}


def test_parse_skips_missing_coordinates(summary):
    s = copy.deepcopy(summary)
    shot = next(p for p in s["plays"] if p.get("shootingPlay") and p["coordinate"]["x"] > 0)
    n = len(es.parse_espn_shots(s))
    shot["coordinate"] = {"x": -214748340, "y": -214748365}
    assert len(es.parse_espn_shots(s)) == n - 1


class Boom:
    def execute(self, *a, **k):
        raise AssertionError("must not touch the database")


def test_disabled_writes_nothing(summary):
    assert es.ingest_espn_game_shots(Boom(), summary, Settings(), NOW) == {"skipped": "disabled"}


def test_enabled_ingest_idempotent_and_readable(pg_session, summary):
    db = pg_session
    on = Settings(nba_espn_shots_enabled=True)
    first = es.ingest_espn_game_shots(db, summary, on, NOW)
    n = len(es.parse_espn_shots(summary))
    assert first["inserted"] == n and n > 0
    assert es.ingest_espn_game_shots(db, summary, on, NOW)["inserted"] == 0
    row = db.execute(select(NbaShot).limit(1)).scalar_one()
    espn_id = row.nba_player_id.split(":", 1)[1]
    pts = rx.player_shot_points(db, espn_id, 2026, "REG")
    mine = [r for r in es.parse_espn_shots(summary) if r["nba_player_id"] == row.nba_player_id]
    assert len(pts) == len(mine)
    assert rx.shot_status(db, "player", espn_id, 2026, "REG") == "usable"


# ------------------------------------------------------------------ zones, ingest hook, backfill

@pytest.mark.parametrize("filename", ["shotchart_team.json", "shotchart_player.json"])
def test_zone_rules_reproduce_official_zones(filename):
    from tests._nba_captured import result_set
    for r in result_set(filename, "Shot_Chart_Detail"):
        assert es.zone_basic(r["LOC_X"], r["LOC_Y"], r["SHOT_TYPE"].startswith("3")) == r["SHOT_ZONE_BASIC"]


def test_zone_backcourt():
    assert es.zone_basic(0, 500, True) == "Backcourt"


def test_preseason_and_play_in_are_not_stored(summary):
    for kind in (1, 5):
        summary["header"]["season"]["type"] = kind
        on = Settings(nba_espn_shots_enabled=True)
        assert es.ingest_espn_game_shots(Boom(), summary, on, NOW) == {"skipped": "season_type"}


def test_persist_feeds_player_and_team_zones_with_league(pg_session, summary):
    db = pg_session
    es.persist_game_shots(db, summary, Settings(nba_espn_shots_enabled=True), NOW)
    parsed = es.parse_espn_shots(summary)
    shooter = parsed[0]["nba_player_id"].split(":")[1]
    zones = rx.player_shot_zones(db, shooter, 2026)
    assert sum(z["fga"] for z in zones) == sum(r["nba_player_id"] == f"espn:{shooter}" for r in parsed)
    assert all(z["league_pct"] is not None for z in zones)
    assert rx.shot_source(db, "player", shooter, 2026) == "espn"

    from src.nba_analytics import teams
    nba_team = next(r["nba_team_id"] for r in parsed if r["nba_team_id"])
    team = teams.nba_to_espn(nba_team)
    n = sum(r["nba_team_id"] == nba_team for r in parsed)
    assert sum(z["fga"] for z in rx.team_shot_zones(db, team, 2026)) == n
    # stats.nba.com rows for the same team replace the ESPN ones instead of adding to them.
    db.add(NbaShot(season=2026, season_type=2, game_id="0022500001", game_event_id=1, nba_player_id="1",
                   nba_team_id=nba_team, loc_x=0, loc_y=0, made=True, zone_basic="Restricted Area"))
    db.commit()
    assert [z["fga"] for z in rx.team_shot_zones(db, team, 2026)] == [1]
    assert rx.shot_source(db, "team", team, 2026) == "nba_stats"
    assert es.refresh_league_zones(db, 2026, "REG", NOW) == {"skipped": "nba_stats"}


def test_persist_never_raises(summary):
    class Broken(Boom):
        def rollback(self):
            self.rolled_back = True
    db = Broken()
    es.persist_game_shots(db, summary, Settings(nba_espn_shots_enabled=True), NOW)
    assert db.rolled_back


def test_backfill_fetches_only_stored_games_without_shots(pg_db_engine, summary):
    import asyncio
    from sqlalchemy.orm import sessionmaker
    from src.models import Game
    factory = sessionmaker(bind=pg_db_engine)
    with factory() as db:
        for eid, season, box in (("401810791", 2026, NOW), ("2", 2026, None), ("3", 2025, NOW)):
            db.add(Game(espn_id=eid, sport="nba", season=season, season_type=2, game_date=NOW,
                        state="post", box_ingested_at=box))
        db.commit()

    class Client:
        calls = []

        async def get_summary(self, sport, eid):
            self.calls.append((sport, eid))
            return summary

    on = Settings(nba_espn_shots_enabled=True)
    first = asyncio.run(es.backfill(factory, Client(), 2026, on, progress=lambda _: None))
    again = asyncio.run(es.backfill(factory, Client(), 2026, on, progress=lambda _: None))
    assert Client.calls == [("nba", "401810791")]
    assert first["shots"] == len(es.parse_espn_shots(summary)) and again["games"] == 0
