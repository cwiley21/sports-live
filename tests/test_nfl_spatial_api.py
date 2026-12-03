"""Public pass-rush endpoints: contract, cache headers, 404/422 matrix, no raw FTN keys."""
import pytest

from src.api import nfl_players, nfl_spatial, nfl_teams
from src.models import ProviderIdLink
from tests._nfl_api_helpers import all_keys, make_env
from tests.test_nfl_spatial_passrush import seed_pass_rush
from tests.test_nflverse_team_queries import ESPN

A, B = "DAL", "PHI"
RAW = {"n_blitzers", "n_pass_rushers", "play_id", "game_id", "passer_player_id", "gsis_id", "ftn_play_id"}
BODY_KEYS = {"subject", "season", "season_type", "seasons", "buckets", "total", "league", "league_total",
             "source_note", "attribution", "available", "last_completed_season", "charting"}
BUCKET_KEYS = {"key", "label", "dropbacks", "attempts", "completions", "epa_sum", "epa_per_dropback",
               "pressure_dropbacks", "pressure_n"}
TEAM = f"/analytics/nfl/teams/{ESPN[B]}/pass-rush"
QB = "/analytics/nfl/players/1001/pass-rush"


@pytest.fixture
def env(monkeypatch):
    db, client, _ = make_env(monkeypatch, nfl_teams.router, nfl_players.router, nfl_spatial.router)
    seed_pass_rush(db, A, B)
    for gsis, espn in (("Q1", "1001"), ("Q3", "1003")):
        db.add(ProviderIdLink(provider="nflverse", sport="nfl", entity_type="player", provider_key=gsis,
                              internal_key=f"espn:{espn}", status="auto", match_rule="crosswalk_id"))
    db.commit()
    yield db, client
    db.close()


def test_team_defense_contract_and_headers(env):
    _, client = env
    r = client.get(TEAM, params={"season": 2022})
    assert r.status_code == 200
    assert r.headers["Cache-Control"] == "public, max-age=300" and "set-cookie" not in r.headers
    body = r.json()
    assert set(body) == BODY_KEYS and body["subject"] == {"kind": "defense", "key": B}
    assert all(set(b) == BUCKET_KEYS for b in body["buckets"] + body["league"])
    assert body["total"]["dropbacks"] == 6 and body["league_total"]["dropbacks"] == 8
    assert not all_keys(body) & RAW


def test_team_offense_side_and_defaults(env):
    _, client = env
    body = client.get(TEAM, params={"side": "offense"}).json()
    assert body["subject"]["kind"] == "offense" and body["season"] == 2022 and body["season_type"] == "REG"
    assert body["total"]["dropbacks"] == 2  # PHI offense: plays 8 and 9


def test_pre_ftn_season_nulls_over_http(env):
    _, client = env
    body = client.get(TEAM, params={"season": 2021}).json()
    first = body["buckets"][0]
    # not charted before FTN: null counts, not zeros
    assert first["dropbacks"] is None and first["attempts"] is None and first["epa_sum"] is None
    assert first["epa_per_dropback"] is None
    assert body["buckets"][3]["dropbacks"] == 2 and body["source_note"] is None


def test_player_pass_rush(env):
    _, client = env
    r = client.get(QB, params={"season": 2022})
    assert r.status_code == 200 and r.headers["Cache-Control"] == "public, max-age=300"
    body = r.json()
    assert set(body) == BODY_KEYS and body["subject"] == {"kind": "qb", "key": "1001"} and body["total"]["dropbacks"] == 6
    assert not all_keys(body) & RAW


def test_unplayed_season_is_unavailable_not_zero_200(env):
    _, client = env
    r = client.get(QB, params={"season": 2023})  # Q1 never played 2023
    assert r.status_code == 200
    body = r.json()
    assert body["available"] is False and body["last_completed_season"] == 2021
    assert client.get(QB, params={"season": 2022}).json()["available"] is True


def test_404_matrix(env):
    _, client = env
    for url in ("/analytics/nfl/teams/99999/pass-rush", "/analytics/nfl/players/9999/pass-rush",
                "/analytics/nfl/players/1003/pass-rush"):
        r = client.get(url)
        assert r.status_code == 404 and r.json() == {"detail": "not_found"}
    # an unlinked ESPN id has no gsis at all
    assert client.get("/analytics/nfl/players/1002/pass-rush").status_code == 404


def test_422_matrix(env):
    _, client = env
    for params in ({"side": "other"}, {"season": 2015}, {"season": 2200}, {"season_type": "XYZ"},
                   {"season": "abc"}):
        assert client.get(TEAM, params=params).status_code == 422
    assert client.get("/analytics/nfl/teams/abc/pass-rush").status_code == 422
    assert client.get("/analytics/nfl/teams/1234567/pass-rush").status_code == 422
    assert client.get("/analytics/nfl/players/abc/pass-rush").status_code == 422
    assert client.get(QB, params={"season_type": "XYZ"}).status_code == 422
    for st in ("both", "POST", "reg"):
        assert client.get(TEAM, params={"season_type": st}).status_code == 200


def test_no_route_collision_with_existing_routers(env):
    _, client = env
    assert client.get(f"/analytics/nfl/teams/{ESPN[B]}", params={"season": 2022}).status_code == 200
    assert client.get("/analytics/nfl/players/1001/advanced").status_code in (200, 404)
    assert client.get(f"/analytics/nfl/teams/{ESPN[B]}/pass-rush").status_code == 200


# ---- plan 22-07: throw zones, run gaps, routes -------------------------------------------------
from sqlalchemy import select  # noqa: E402

from src.models import NflversePlay, NflverseParticipation  # noqa: E402
from tests.test_nfl_spatial_zones import G22, seed_zones  # noqa: E402

ZONE_RAW = RAW | {"passer_player_id", "receiver_player_id", "rusher_player_id", "R1", "Q1", "B1"}
THROW_KEYS = {"subject", "season", "season_type", "seasons", "available", "last_completed_season", "cells",
              "total", "league", "league_total", "attribution", "season_in_progress", "season_games_scored"}
CELL_KEYS = {"lane", "depth", "lane_label", "depth_label", "attempts", "completions", "completion_pct",
             "epa_sum", "epa_per_attempt"}
GAP_KEYS = {"subject", "season", "season_type", "seasons", "available", "last_completed_season", "buckets",
            "total", "league", "league_total", "attribution", "season_in_progress", "season_games_scored",
            "charting"}
BUCKET_KEYS_GAP = {"key", "label", "location", "gap", "carries", "yards", "ypc", "success_n", "success_pct"}
ROUTE_KEYS = {"subject", "season", "season_type", "seasons", "available", "last_completed_season", "routes",
              "total", "source_note", "attribution"}


@pytest.fixture
def zenv(monkeypatch):
    db, client, _ = make_env(monkeypatch, nfl_teams.router, nfl_players.router, nfl_spatial.router)
    seed_zones(db, A, B)
    for gsis, espn in (("Q1", "1001"), ("R1", "1005"), ("B1", "1006")):
        db.add(ProviderIdLink(provider="nflverse", sport="nfl", entity_type="player", provider_key=gsis,
                              internal_key=f"espn:{espn}", status="auto", match_rule="crosswalk_id"))
    for pid, route in ((1, "GO"), (2, "GO"), (3, "SLANT"), (4, "POST"), (5, None)):
        db.add(NflverseParticipation(nflverse_game_id=G22, play_id=pid, season=2022, route=route))
    db.commit()
    yield db, client
    db.close()


def _ok(r):
    assert r.status_code == 200
    assert r.headers["Cache-Control"] == "public, max-age=300" and "set-cookie" not in r.headers
    return r.json()


def test_team_throw_zones_contract(zenv):
    _, client = zenv
    body = _ok(client.get(f"/analytics/nfl/teams/{ESPN[A]}/throw-zones", params={"season": 2022}))
    assert set(body) == THROW_KEYS and body["subject"] == {"kind": "offense", "key": A}
    assert all(set(c) == CELL_KEYS for c in body["cells"] + body["league"])
    assert sum(c["attempts"] for c in body["cells"]) == body["total"]["attempts"] == 8
    assert sum(c["attempts"] for c in body["league"]) == body["league_total"]["attempts"] == 9
    assert not all_keys(body) & ZONE_RAW
    d = _ok(client.get(f"/analytics/nfl/teams/{ESPN[A]}/throw-zones", params={"side": "defense", "season": 2022}))
    assert d["total"]["attempts"] == 1


def test_player_throw_zones_roles(zenv):
    _, client = zenv
    q = _ok(client.get("/analytics/nfl/players/1001/throw-zones", params={"season": 2022}))
    assert set(q) == THROW_KEYS and q["subject"] == {"kind": "qb", "key": "1001"}
    assert sum(c["completions"] for c in q["cells"]) == q["total"]["completions"] == 4
    r = _ok(client.get("/analytics/nfl/players/1005/throw-zones", params={"role": "receiver", "season": 2022}))
    assert r["subject"]["kind"] == "receiver" and r["total"]["attempts"] == 8
    assert client.get("/analytics/nfl/players/1001/throw-zones", params={"role": "kicker"}).status_code == 422


def test_team_run_gaps_contract(zenv):
    _, client = zenv
    body = _ok(client.get(f"/analytics/nfl/teams/{ESPN[A]}/run-gaps", params={"season": 2022}))
    assert set(body) == GAP_KEYS and all(set(b) == BUCKET_KEYS_GAP for b in body["buckets"] + body["league"])
    assert sum(b["carries"] for b in body["buckets"]) == body["total"]["carries"] == 8
    assert sum(b["yards"] for b in body["buckets"]) == pytest.approx(body["total"]["yards"])
    assert {b["key"] for b in body["buckets"]} >= {"middle", "not_recorded"}
    assert not all_keys(body) & ZONE_RAW


def test_player_run_gaps_contract(zenv):
    _, client = zenv
    body = _ok(client.get("/analytics/nfl/players/1006/run-gaps", params={"season": 2022}))
    assert body["subject"] == {"kind": "rusher", "key": "1006"} and body["total"]["carries"] == 7
    mid = next(b for b in body["buckets"] if b["key"] == "middle")
    assert mid["label"] == "Middle (no gap)" and mid["carries"] == 1


def test_player_routes_contract_and_sum_to_targets(zenv):
    db, client = zenv
    body = _ok(client.get("/analytics/nfl/players/1005/routes", params={"season": 2022}))
    assert set(body) == ROUTE_KEYS and body["available"] is True and body["last_completed_season"] == 2022
    routes = {r["route"]: r for r in body["routes"]}
    assert routes["GO"]["targets"] == 2 and routes["unknown"]["targets"] == 4   # NULL route + no row
    assert routes["SLANT"]["catches"] == 1
    direct = db.execute(select(NflversePlay).where(
        NflversePlay.receiver_player_id == "R1", NflversePlay.season == 2022,
        NflversePlay.pass_attempt == 1, NflversePlay.two_point_attempt == 0, NflversePlay.game_id == G22)).scalars().all()
    assert sum(r["targets"] for r in body["routes"]) == body["total"]["targets"] == len(direct)
    assert not all_keys(body) & ZONE_RAW


def test_unpublished_season_available_false(zenv):
    _, client = zenv
    r = client.get("/analytics/nfl/players/1005/routes", params={"season": 2026})
    body = _ok(r)
    assert body["available"] is False and body["last_completed_season"] == 2022
    assert body["routes"] == [] and body["total"] is None
    t = _ok(client.get(f"/analytics/nfl/teams/{ESPN[A]}/throw-zones", params={"season": 2026}))
    assert t["available"] is False and all(c["completion_pct"] is None for c in t["cells"])
    g = _ok(client.get(f"/analytics/nfl/teams/{ESPN[A]}/run-gaps", params={"season": 2026}))
    assert g["available"] is False


def test_zone_404_422_matrix(zenv):
    _, client = zenv
    for url in ("/analytics/nfl/teams/99999/throw-zones", "/analytics/nfl/teams/99999/run-gaps",
                "/analytics/nfl/players/9999/throw-zones", "/analytics/nfl/players/9999/run-gaps",
                "/analytics/nfl/players/9999/routes",
                "/analytics/nfl/players/1005/run-gaps"):   # linked receiver with no carries
        r = client.get(url)
        assert r.status_code == 404 and r.json() == {"detail": "not_found"}
    t = f"/analytics/nfl/teams/{ESPN[A]}"
    for path, params in ((f"{t}/throw-zones", {"side": "x"}), (f"{t}/run-gaps", {"side": "x"}),
                         (f"{t}/throw-zones", {"season": 2015}), (f"{t}/run-gaps", {"season": 2200}),
                         ("/analytics/nfl/players/1005/routes", {"season_type": "XYZ"}),
                         ("/analytics/nfl/players/abc/routes", {}),
                         ("/analytics/nfl/players/1001/run-gaps", {"season": "abc"}),
                         ("/analytics/nfl/teams/abc/run-gaps", {})):
        assert client.get(path, params=params).status_code == 422


def test_zone_routes_do_not_collide(zenv):
    _, client = zenv
    assert client.get(f"/analytics/nfl/teams/{ESPN[B]}", params={"season": 2022}).status_code == 200
    assert client.get("/analytics/nfl/players/1001/advanced").status_code in (200, 404)
    assert client.get(f"/analytics/nfl/teams/{ESPN[B]}/pass-rush").status_code in (200, 404)


# ---- plan 22-08: drive chart ---------------------------------------------------------------------
import json as _json  # noqa: E402
from pathlib import Path as _Path  # noqa: E402

from src.models import Game, NflverseGame  # noqa: E402

_FIX = _Path(__file__).parent / "fixtures" / "ingest" / "nfl_summary_final.json"
DRIVE_RAW = {"game_id", "play_id", "passer_player_id", "gsis_id", "n_blitzers", "n_pass_rushers", "ftn_play_id"}


class _Fetch:
    def __init__(self, fail=False):
        self.calls, self.fail, self.state = [], fail, None

    async def __call__(self, game_id):
        self.calls.append(game_id)
        if self.fail:
            raise RuntimeError("secret upstream text http://espn.example/x")
        data = _json.loads(_FIX.read_text(encoding="utf-8"))
        if self.state is not None:  # override ESPN's header status (the fixture is a final game)
            data["header"]["competitions"][0]["status"]["type"]["state"] = self.state
        return data


@pytest.fixture
def denv(monkeypatch):
    db, client, _ = make_env(monkeypatch, nfl_teams.router, nfl_players.router, nfl_spatial.router)
    fetch = _Fetch()
    monkeypatch.setattr(nfl_spatial.nfl_data, "_fetch_summary_raw", fetch)
    for eid, state in (("5001", "pre"), ("5002", "in"), ("5003", "post"), ("5004", "post")):
        db.add(Game(espn_id=eid, sport="nfl", season=2022, state=state, home_team_abbr="PHI",
                    away_team_abbr="DAL"))
    db.add(NflverseGame(game_id="2022_01_DAL_PHI", season=2022, season_type="REG", home_team="PHI",
                        away_team="DAL", espn="5003"))
    for pid, drive, yl, yds, pt in ((1, 1, 70.0, 5.0, "pass"), (2, 1, 65.0, 4.0, "run"),
                                    (3, None, None, None, "kickoff"), (4, 2, 80.0, None, "punt")):
        db.add(NflversePlay(game_id="2022_01_DAL_PHI", play_id=pid, season=2022, season_type="REG",
                            posteam="DAL", play_type=pt, fixed_drive=drive, yardline_100=yl, yards_gained=yds,
                            fixed_drive_result="Touchdown" if drive == 1 else "Punt", qtr=1))
    db.commit()
    yield db, client, fetch
    db.close()


def test_drives_pre_is_empty_and_never_calls_espn(denv):
    _, client, fetch = denv
    r = client.get("/analytics/nfl/games/5001/drives")
    assert r.status_code == 200 and r.json()["drives"] == [] and r.json()["totals"]["plays"] == 0
    assert fetch.calls == []


def test_drives_live_path(denv):
    _, client, fetch = denv
    fetch.state = "in"
    r = client.get("/analytics/nfl/games/5002/drives")
    assert r.status_code == 200 and r.headers["Cache-Control"] == "public, max-age=15"
    body = r.json()
    assert body["source"] == "espn" and body["live"] is True and body["live_verified"] is False
    assert "drives.current" in body["source_note"] and fetch.calls == ["5002"]
    assert len(body["drives"]) == 2 and body["totals"]["source_plays"] == 16
    assert all({"end_yardline_100", "start_clock"} <= set(d) for d in body["drives"])
    assert body["drives"][0]["end_yardline_100"] == 88 and body["drives"][0]["start_clock"] == "3:42"


def _stale_pre(db, eid="5005", hours_ago=2):
    from datetime import datetime, timedelta, timezone
    kick = (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).replace(tzinfo=None)
    db.add(Game(espn_id=eid, sport="nfl", season=2026, state="pre", game_date=kick,
                home_team_abbr="CLE", away_team_abbr="LV"))
    db.commit()


def test_drives_stale_pre_after_kickoff_uses_espn_live(denv):
    db, client, fetch = denv
    _stale_pre(db)
    fetch.state = "in"
    r = client.get("/analytics/nfl/games/5005/drives")
    body = r.json()
    assert r.status_code == 200 and fetch.calls == ["5005"]
    assert body["source"] == "espn" and body["live"] is True and body["live_verified"] is False
    assert len(body["drives"]) == 2 and r.headers["Cache-Control"] == "public, max-age=15"


def test_drives_stale_pre_after_final_whistle_is_final(denv):
    db, client, fetch = denv
    _stale_pre(db, hours_ago=30)
    r = client.get("/analytics/nfl/games/5005/drives")
    body = r.json()
    assert fetch.calls == ["5005"] and body["live"] is False and body["live_verified"] is True
    assert len(body["drives"]) == 2 and r.headers["Cache-Control"] == "public, max-age=300"
    assert body["source_note"] is None


def test_drives_stale_pre_espn_not_started_is_empty(denv):
    db, client, fetch = denv
    _stale_pre(db, hours_ago=0.1)
    fetch.state = "pre"
    r = client.get("/analytics/nfl/games/5005/drives")
    assert r.json()["drives"] == [] and r.headers["Cache-Control"] == "public, max-age=60"


def test_drives_future_pre_never_calls_espn(denv):
    db, client, fetch = denv
    _stale_pre(db, hours_ago=-3)
    assert client.get("/analytics/nfl/games/5005/drives").json()["drives"] == [] and fetch.calls == []


def test_drives_stale_in_after_final_is_not_live(denv):
    _, client, fetch = denv
    body = client.get("/analytics/nfl/games/5002/drives").json()
    assert fetch.calls == ["5002"] and body["live"] is False and len(body["drives"]) == 2


def test_drives_final_stored(denv):
    _, client, fetch = denv
    r = client.get("/analytics/nfl/games/5003/drives")
    assert r.status_code == 200 and r.headers["Cache-Control"] == "public, max-age=300"
    assert "set-cookie" not in r.headers and fetch.calls == []
    body = r.json()
    assert body["source"] == "stored" and body["live"] is False
    assert body["totals"] == {"drives": 2, "plays": 3, "unassigned_plays": 1, "source_plays": 4}
    d1, d2 = body["drives"]
    assert d1["start_yardline_100"] == 70.0 and d1["yards"] == 9.0 and d1["result"] == "Touchdown"
    assert d2["yards"] is None and d2["plays"][0]["play_type"] == "punt"
    assert not all_keys(body) & DRIVE_RAW and "2022_01_DAL_PHI" not in r.text
    assert body["live"] is False and body["live_verified"] is True
    assert all({"end_yardline_100", "start_clock"} <= set(d) for d in body["drives"])
    assert d1["end_yardline_100"] == 0.0 and d2["end_yardline_100"] == 80.0
    assert d1["start_clock"] is None and d2["start_clock"] is None  # seed has no game_seconds_remaining: null, not ""


def test_drives_final_falls_back_to_espn(denv):
    _, client, fetch = denv
    r = client.get("/analytics/nfl/games/5004/drives")
    body = r.json()
    assert r.status_code == 200 and body["source"] == "espn" and body["live"] is False
    assert body["live_verified"] is True and fetch.calls == ["5004"]
    assert len(body["drives"]) == 2 and body["drives"][0]["start_yardline_100"] == 76
    assert r.headers["Cache-Control"] == "public, max-age=300"
    assert body["teams"] == {"home": "DAL", "away": "TB"}


def test_drives_mapped_game_without_game_row_is_stored(denv):
    db, client, _ = denv
    db.query(Game).filter(Game.espn_id == "5003").delete()
    db.commit()
    body = client.get("/analytics/nfl/games/5003/drives").json()
    assert body["source"] == "stored" and body["teams"] == {"home": "PHI", "away": "DAL"}


def test_drives_404_422_503(denv, monkeypatch):
    _, client, _ = denv
    r = client.get("/analytics/nfl/games/9999/drives")
    assert r.status_code == 404 and r.json() == {"detail": "not_found"}
    assert client.get("/analytics/nfl/games/bad$id/drives").status_code == 422
    monkeypatch.setattr(nfl_spatial.nfl_data, "_fetch_summary_raw", _Fetch(fail=True))
    for gid in ("5002", "5004"):
        r = client.get(f"/analytics/nfl/games/{gid}/drives")
        assert r.status_code == 503 and r.json() == {"detail": "upstream_unavailable"}
        assert "secret" not in r.text and "espn.example" not in r.text


def test_drives_503_logs_cause_server_side_only(denv, monkeypatch, caplog):
    import logging
    _, client, _ = denv
    monkeypatch.setattr(nfl_spatial.nfl_data, "_fetch_summary_raw", _Fetch(fail=True))
    with caplog.at_level(logging.ERROR, logger=nfl_spatial.logger.name):
        r = client.get("/analytics/nfl/games/5002/drives")
    assert r.status_code == 503 and r.json() == {"detail": "upstream_unavailable"}
    assert "secret" not in r.text
    assert any("drive chart failed" in rec.getMessage() and rec.exc_info for rec in caplog.records)
    assert any("secret upstream text" in str(rec.exc_info[1]) for rec in caplog.records if rec.exc_info)


def test_drives_endpoint_survives_nan_inf_and_bad_abbreviations(denv, monkeypatch):
    _, client, _ = denv
    summ = _json.loads(_FIX.read_text(encoding="utf-8"))
    summ["drives"]["previous"][0]["plays"][0]["statYardage"] = "nan"
    summ["drives"]["previous"][0]["plays"][1]["start"]["yardsToEndzone"] = "inf"
    summ["drives"]["previous"][0]["yards"] = "1e999"
    summ["drives"]["previous"][1]["team"]["abbreviation"] = 42

    async def fetch(_gid):
        return summ

    monkeypatch.setattr(nfl_spatial.nfl_data, "_fetch_summary_raw", fetch)
    r = client.get("/analytics/nfl/games/5002/drives")
    assert r.status_code == 200
    body = r.json()
    assert len(body["drives"]) == 2 and body["drives"][0]["yards"] is None
    assert body["drives"][1]["team"] is None
    assert body["drives"][0]["plays"][0]["yards"] is None
