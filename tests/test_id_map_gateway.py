"""Phase 31 ID-01/ID-03: gateway translates fallback ids to ESPN ids, drops and counts the rest."""
import copy
import json
import logging
from datetime import date, datetime

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

import src.data.mlb as _mlb
import src.data.nba as _nba
import src.data.nfl as _nfl
from src.config.settings import settings as _settings
from src.core import database, live_status
from src.data import live_gateway
from src.ingest.parse_util import fold_name
from src.linking import cache as cache_mod
from src.linking import translate as translate_mod
from src.models import Game, Player, ProviderIdLink
from tests.test_live_gateway import (  # noqa: F401  (fixtures and helpers shared with the gateway suite)
    _espn_reader, _gw_clean, _rgame, _route_clean, _status_error, chain)

PROV = "fakeprov"  # the provider key the shared `chain` fixture registers


def _link(sport, etype, key, internal, status="confirmed"):
    return ProviderIdLink(provider=PROV, sport=sport, entity_type=etype, provider_key=key,
                          internal_key=internal, status=status, match_rule="manual", locked=True)


@pytest.fixture()
def fb(chain, monkeypatch, pg_session):
    """Chain with a fake fallback, ESPN failing, and SessionLocal on the test database."""
    monkeypatch.setattr(database, "SessionLocal",
                        sessionmaker(bind=pg_session.get_bind(), expire_on_commit=False))
    monkeypatch.setattr(_settings, "id_map_seed_enabled", False)
    monkeypatch.setattr(_settings, "id_map_request_writes_enabled", False)
    cache_mod.clear_all()
    _route_clean()
    live_gateway.reset_last_good()
    for mod in (_nfl, _nba, _mlb):
        _espn_reader(monkeypatch, mod=mod, error=_status_error(403))
    yield chain
    cache_mod.clear_all()
    _route_clean()


def _seed_links(db, sport="nfl"):
    db.add_all([_link(sport, "team", "FT1", "espn:14"), _link(sport, "team", "FT2", "espn:26"),
                _link(sport, "game", "FG1", "espn:9001")])
    db.commit()


def _logos(team_id):
    base = f"https://cdn.fakeprov.test/teams/{team_id}"
    return {"logo": f"{base}/logo.png", "logoDark": f"{base}/logo-dark.png"}


def _fgame(gid, home="FT1", away="FT2", **extra):
    # Realistic sides: provider team ids (FT1/FT2) plus the provider's display abbreviations, and
    # logo URLs keyed by the provider team id, as real provider logo CDNs are (WR-02, iteration 3).
    g = _rgame(gid)
    g["homeTeam"] = {**g["homeTeam"], "id": home, "abbreviation": "LAR", "name": "Rams",
                     **_logos(home)}
    g["awayTeam"] = {**g["awayTeam"], "id": away, "abbreviation": "SEA", "name": "Seahawks",
                     **_logos(away)}
    g.update(extra)
    return g


def _board(*games, **extra):
    return {"games": list(games), "lastUpdated": "n", "week": 1, "season": 2026, "is_stale": False, **extra}


def _seed_game_row(db, sport="nfl", espn_id="9001"):
    """The ESPN game FG1 maps to, with its ESPN team ids (home 14, away 26)."""
    db.add(Game(espn_id=espn_id, sport=sport, season=2026, season_type=2, week=1,
                game_date=datetime(2026, 9, 14, 17, 0), home_team_id="14", home_team_abbr="LAR",
                away_team_id="26", away_team_abbr="SEA"))
    db.commit()


def _links_count(db):
    db.expire_all()
    return db.execute(select(func.count()).select_from(ProviderIdLink)).scalar_one()


def test_mapped_game_gets_espn_game_and_team_ids(fb, pg_session):
    from fastapi.testclient import TestClient
    import main
    _seed_links(pg_session)
    fb.body = _board(_fgame("FG1"))
    r = TestClient(main.app).get("/games")
    assert r.status_code == 200 and r.headers["x-live-source"] == PROV
    game = r.json()["games"][0]
    assert game["id"] == "9001"
    assert game["homeTeam"]["id"] == "14" and game["awayTeam"]["id"] == "26"
    # WR-02 (iteration 3): provider logo URLs (keyed by the provider team id) never ship.
    for side in ("homeTeam", "awayTeam"):
        assert game[side]["logo"] is None and game[side]["logoDark"] is None
    for key in ("FG1", "FT1", "FT2", "fakeprov"):
        assert key not in r.text
    assert r.headers["x-live-unmapped"] == "0"
    assert "no-store" not in r.headers.get("cache-control", "")


def test_unmapped_game_removed_counted_and_logged(fb, pg_session, caplog):
    from fastapi.testclient import TestClient
    import main
    _seed_links(pg_session)
    fb.body = _board(_fgame("FG1"), _fgame("FG-NOPE"), lastUpdated="stamp")
    with caplog.at_level(logging.INFO, logger="src.linking.translate"):
        r = TestClient(main.app).get("/games")
    body = r.json()
    assert [g["id"] for g in body["games"]] == ["9001"]
    assert r.headers["x-live-unmapped"] == "1"
    assert r.headers["cache-control"] == "no-store"  # a partial answer is never cached
    assert "id_map unmapped=1 provider=fakeprov sport=nfl capability=live_scoreboard" in caplog.text \
        or "id_map unmapped=1 provider=fakeprov sport=nfl" in caplog.text
    assert {"games", "lastUpdated", "week", "season"} <= set(body)
    assert body["lastUpdated"] == "stamp" and body["week"] == 1


def test_partial_answer_not_cached_in_route_cache(fb, pg_session):
    import main
    _seed_links(pg_session)
    fb.body = _board(_fgame("FG-NOPE"))
    import asyncio
    live = asyncio.run(main._cached_live(main.scoreboard_cache, "scoreboard",
                                         live_gateway.for_sport("nfl").scoreboard))
    assert live.unmapped == 1
    assert main.scoreboard_cache.get("scoreboard") is None


def test_espn_source_and_switch_off_header_zero(monkeypatch, pg_session):
    from fastapi.testclient import TestClient
    import main
    _route_clean()
    monkeypatch.setattr(_settings, "live_fallback_enabled", False)
    _espn_reader(monkeypatch, body=_board(_rgame("77")))
    r = TestClient(main.app).get("/games")
    assert r.status_code == 200 and r.headers["x-live-unmapped"] == "0"
    assert r.json()["games"][0]["id"] == "77"
    _route_clean()


@pytest.mark.asyncio
async def test_espn_source_untouched_with_switch_on(chain, monkeypatch):
    _route_clean()
    _espn_reader(monkeypatch, body=_board(_rgame("77")))
    result = await live_gateway.for_sport("nfl").scoreboard()
    assert result.source == "espn" and result.unmapped == 0
    assert result.body["games"][0]["id"] == "77"


def test_score_guard_and_store_see_only_espn_ids(fb, pg_session):
    from fastapi.testclient import TestClient
    import main
    _seed_links(pg_session)
    seen = []
    real = live_status.score_guard.apply

    def spy(sport, game_id, game):
        seen.append(game_id)
        return real(sport, game_id, game)

    live_status.score_guard.apply = spy
    try:
        fb.body = _board(_fgame("FG1"), _fgame("FG-NOPE"))
        TestClient(main.app).get("/games")
    finally:
        del live_status.score_guard.apply
    assert seen == ["9001"]
    stored = live_gateway.get(("nfl", "live_scoreboard"))
    assert stored is not None
    assert [g["id"] for g in stored[1]["games"]] == ["9001"]
    assert {g["homeTeam"]["id"] for g in stored[1]["games"]} == {"14"}


def test_writes_gated_off(fb, pg_session, monkeypatch):
    from fastapi.testclient import TestClient
    import main
    _seed_links(pg_session)
    calls = []
    real = translate_mod.service.link_record
    monkeypatch.setattr(translate_mod.service, "link_record",
                        lambda *a, **k: (calls.append(1), real(*a, **k))[1])
    before = _links_count(pg_session)
    fb.body = _board(_fgame("FG1"), _fgame("FG-NEW", startTime="2026-09-14T17:00:00Z"))
    r = TestClient(main.app).get("/games")
    assert calls == [] and _links_count(pg_session) == before
    assert [g["id"] for g in r.json()["games"]] == ["9001"]
    assert r.headers["x-live-unmapped"] == "1"


def test_writes_on_links_single_schedule_candidate(fb, pg_session, monkeypatch):
    from fastapi.testclient import TestClient
    import main
    monkeypatch.setattr(_settings, "id_map_request_writes_enabled", True)
    _seed_links(pg_session)
    pg_session.add(Game(espn_id="9100", sport="nfl", season=2026, season_type=2, week=1,
                        game_date=datetime(2026, 9, 14, 17, 0), home_team_id="14", home_team_abbr="LAR",
                        away_team_id="26", away_team_abbr="SEA"))
    pg_session.commit()
    fb.body = _board(_fgame("FG-NEW", startTime="2026-09-14T17:00:00Z", seasonType=2))
    r = TestClient(main.app).get("/games")
    assert [g["id"] for g in r.json()["games"]] == ["9100"]
    pg_session.expire_all()
    row = pg_session.execute(select(ProviderIdLink).where(
        ProviderIdLink.provider_key == "FG-NEW")).scalar_one()
    assert row.status == "auto" and row.internal_key == "espn:9100"


def test_writes_on_unparseable_kickoff_quarantines_not_500(fb, pg_session, monkeypatch):
    """CR-02: one fallback game with startTime "TBD" must not fail the whole scoreboard."""
    from fastapi.testclient import TestClient
    import main
    monkeypatch.setattr(_settings, "id_map_request_writes_enabled", True)
    _seed_links(pg_session)
    fb.body = _board(_fgame("FG1"), _fgame("FG-TBD", startTime="TBD", seasonType=2))
    r = TestClient(main.app).get("/games")
    assert r.status_code == 200
    assert [g["id"] for g in r.json()["games"]] == ["9001"]
    assert r.headers["x-live-unmapped"] == "1"


def test_translation_error_takes_stale_path_not_500(fb, pg_session, monkeypatch):
    """CR-02: an unexpected translation error falls back to the saved copy instead of a 500."""
    from fastapi.testclient import TestClient
    import main
    _seed_links(pg_session)
    fb.body = _board(_fgame("FG1"))
    client = TestClient(main.app)
    assert client.get("/games").status_code == 200  # stores a translated last-good copy
    _route_clean()

    def boom(*a, **k):
        raise AttributeError("bad payload")

    monkeypatch.setattr(translate_mod, "translate_ids", boom)
    r = client.get("/games")
    assert r.status_code == 200 and r.headers["x-live-freshness"] == "stale"
    assert [g["id"] for g in r.json()["games"]] == ["9001"]


def test_unmapped_summary_never_returns_synthetic_id(fb, pg_session):
    from fastapi.testclient import TestClient
    import main
    _seed_links(pg_session)
    body = _fgame("FG-NOPE")
    body.pop("isLive")
    body.update(lastUpdated="n", is_stale=False)
    fb.body = body
    r = TestClient(main.app).get("/games/401")
    assert r.status_code == 503
    assert "FG-NOPE" not in r.text


def test_summary_mapped_game_translates(fb, pg_session):
    from fastapi.testclient import TestClient
    import main
    _seed_links(pg_session)
    body = _fgame("FG1")
    body.pop("isLive")
    body.update(lastUpdated="n", is_stale=False)
    fb.body = body
    r = TestClient(main.app).get("/games/9001")
    assert r.status_code == 200 and r.json()["id"] == "9001"
    assert r.json()["homeTeam"]["id"] == "14"


@pytest.mark.asyncio
async def test_summary_for_a_different_game_is_unmapped(fb, pg_session):
    """WR-01: a body that maps to ESPN 9001 is never served (or stored) under another game id."""
    from src.providers.base import GAME_SUMMARY, CapabilityUnavailable
    _seed_links(pg_session, "nba")
    body = _fgame("FG1")
    body.pop("isLive")
    body.update(lastUpdated="n", is_stale=False)
    fb.body = body
    with pytest.raises(CapabilityUnavailable):
        await live_gateway.for_sport("nba").summary("4242")
    assert live_gateway.get(("nba", GAME_SUMMARY, "4242")) is None


@pytest.mark.asyncio
async def test_summary_leaders_and_situation_never_ship_provider_ids(fb, pg_session):
    """CR-01: every id-bearing field is translated or dropped; no provider key leaves the gateway."""
    import json
    _seed_links(pg_session)
    body = _fgame("FG1")
    body.pop("isLive")
    body.update(lastUpdated="n", is_stale=False,
                currentSituation={"possession": "FT2", "possessionTeam": "FT2", "down": 1},
                leaders=[{"athlete_id": "FP-LEAD", "player": "Nobody Known", "team": "SEA",
                          "category": "Passing"}])
    fb.body = body
    result = await live_gateway.for_sport("nfl").summary("9001")
    out = result.body
    assert out["currentSituation"]["possession"] == "26"
    assert out["currentSituation"]["possessionTeam"] == "26"
    assert out["leaders"] == [] and result.unmapped == 1
    text = json.dumps(out)
    for key in ("FG1", "FT1", "FT2", "FP-LEAD"):
        assert key not in text


def test_game_with_unmappable_away_team_only_is_dropped(fb, pg_session):
    """CR-01: each side is checked on its own, so an away-only provider team id cannot slip out."""
    from fastapi.testclient import TestClient
    import main
    _seed_links(pg_session)
    game = _fgame("FG1", away="FT-NOPE")
    game["homeTeam"].pop("id")
    fb.body = _board(game)
    r = TestClient(main.app).get("/games")
    assert r.json()["games"] == [] and r.headers["x-live-unmapped"] == "1"
    assert "FT-NOPE" not in r.text


def test_cors_exposes_unmapped_header():
    import main
    cors = [m for m in main.app.user_middleware if m.cls.__name__ == "CORSMiddleware"][0]
    assert "X-Live-Unmapped" in cors.kwargs["expose_headers"]


# ----------------------------------------------------------------------------- players

BORN = date(1999, 1, 2)


def _box(game_id, *athletes, team="LAR"):
    side = {"team": team, "categories": [{"name": "passing", "title": "Passing", "labels": [], "totals": {},
                                           "athletes": list(athletes)}], "teamStats": []}
    empty = {"team": "SEA", "categories": [], "teamStats": []}
    return {"gameId": game_id, "teams": [side, empty], "homeTeam": side, "awayTeam": empty,
            "lastUpdated": "n", "is_stale": False}


def _ath(pid, name, pos="QB"):
    # The headshot embeds the provider player id, as real provider CDN URLs do (WR-03).
    return {"id": pid, "name": name, "position": pos, "jersey": "1",
            "headshot": f"https://cdn.fakeprov.test/headshots/{pid}.png", "stats": {},
            "birth_date": "1999-01-02"}


@pytest.mark.asyncio
@pytest.mark.parametrize("sport", ["nfl", "nba", "mlb"])
async def test_player_path_uses_match_player_cached(fb, pg_session, monkeypatch, sport):
    _seed_links(pg_session, sport)
    _seed_game_row(pg_session, sport)
    # WR-01 (iteration 2): the box side carries a display abbreviation ("LAR"), never an id. Its
    # ESPN team id comes from the mapped ESPN game's home side (Game 9001, home 14), so NBA and
    # MLB map too; the abbreviation is never looked up as a provider team key.
    pg_session.add(Player(espn_id="P9001", sport=sport, name="Zed Quarterback",
                          search_name=fold_name("Zed Quarterback"), position_abbr="QB",
                          birth_date=BORN, current_team_abbr="LAR", current_team_id="14"))
    pg_session.commit()
    spied = []
    real = translate_mod.match_player_cached
    monkeypatch.setattr(translate_mod, "match_player_cached",
                        lambda db, rec: (spied.append(rec.provider_key), real(db, rec))[1])
    matched = []
    real_mp = cache_mod.matcher.match_player
    monkeypatch.setattr(cache_mod.matcher, "match_player",
                        lambda db, rec: (matched.append(rec.provider_key), real_mp(db, rec))[1])
    fb.body = _box("FG1", _ath("FP1", "Zed Quarterback"), _ath("FP2", "Nobody Known"), team="LAR")
    gw = live_gateway.for_sport(sport)
    first = await gw.boxscore("9001")
    assert spied == ["FP1", "FP2"]
    assert first.unmapped == 1
    assert first.body["gameId"] == "9001"
    ids = [a["id"] for a in first.body["homeTeam"]["categories"][0]["athletes"]]
    assert ids == ["P9001"]
    assert [a["id"] for a in first.body["teams"][0]["categories"][0]["athletes"]] == ["P9001"]
    # WR-03: the kept entry ships no provider headshot (it embedded the provider id).
    assert first.body["homeTeam"]["categories"][0]["athletes"][0]["headshot"] is None
    assert "FP1" not in json.dumps(first.body) and "FP2" not in json.dumps(first.body)
    assert matched.count("FP2") == 1
    _route_clean()
    fb.body = _box("FG1", _ath("FP1", "Zed Quarterback"), _ath("FP2", "Nobody Known"), team="LAR")
    second = await gw.boxscore("9001")
    assert second.unmapped == 1
    assert matched.count("FP2") == 1  # negative cache: not re-matched within 900s


@pytest.mark.asyncio
async def test_writes_on_player_miss_reaches_review_queue_once_per_window(fb, pg_session, monkeypatch):
    """WR-02: with writes on, an unmatched player is stored as quarantined (review queue), and the
    negative cache keeps a repeat request from writing it again within the window."""
    monkeypatch.setattr(_settings, "id_map_request_writes_enabled", True)
    _seed_links(pg_session)
    calls = []
    real = translate_mod.service.link_record
    monkeypatch.setattr(translate_mod.service, "link_record",
                        lambda db, rec, **k: (calls.append(rec.provider_key), real(db, rec, **k))[1])
    gw = live_gateway.for_sport("nfl")
    fb.body = _box("FG1", _ath("FP2", "Nobody Known"))
    first = await gw.boxscore("9001")
    assert first.unmapped == 1 and first.body["homeTeam"]["categories"][0]["athletes"] == []
    pg_session.expire_all()
    row = pg_session.execute(select(ProviderIdLink).where(
        ProviderIdLink.entity_type == "player", ProviderIdLink.provider_key == "FP2")).scalar_one()
    assert row.status == "quarantined" and row.internal_key is None
    _route_clean()
    fb.body = _box("FG1", _ath("FP2", "Nobody Known"))
    await gw.boxscore("9001")
    assert calls.count("FP2") == 1


@pytest.mark.asyncio
async def test_player_team_never_matched_by_abbreviation(fb, pg_session):
    """WR-08: a box side whose team has no ESPN team id (no mapped game row) cannot auto-match on
    abbreviation, even though the provider's "LAR" equals the player's abbreviation."""
    _seed_links(pg_session, "nba")
    pg_session.add(Player(espn_id="P77", sport="nba", name="Abbr Only", search_name=fold_name("Abbr Only"),
                          position_abbr="QB", birth_date=BORN, current_team_abbr="LAR", current_team_id="14"))
    pg_session.commit()
    fb.body = _box("FG1", _ath("FP77", "Abbr Only"))
    result = await live_gateway.for_sport("nba").boxscore("9001")
    assert result.unmapped == 1
    assert result.body["homeTeam"]["categories"][0]["athletes"] == []


@pytest.mark.asyncio
async def test_writes_off_rejected_player_link_is_never_overridden(fb, pg_session):
    """CR-01 (iteration 2): with writes off, a reviewer's rejected player link wins over an
    exact-profile match; the provider id is dropped and counted, not served as the ESPN id.

    WR-01 (iteration 3): the mapped Game row is seeded so the box side resolves to ESPN team 14
    and the exact-profile rule really would fire. The control request proves it (FP1 maps to
    P9001 with no rejected link), so only the lock guard can make the second request drop FP1."""
    _seed_links(pg_session)
    _seed_game_row(pg_session)
    pg_session.add(Player(espn_id="P9001", sport="nfl", name="Zed Quarterback",
                          search_name=fold_name("Zed Quarterback"), position_abbr="QB",
                          birth_date=BORN, current_team_abbr="LAR", current_team_id="14"))
    pg_session.commit()
    gw = live_gateway.for_sport("nfl")
    # Control: without the rejected link, the same body maps FP1 -> P9001 by exact profile.
    fb.body = _box("FG1", _ath("FP1", "Zed Quarterback"))
    control = await gw.boxscore("9001")
    assert control.unmapped == 0
    assert [a["id"] for a in control.body["homeTeam"]["categories"][0]["athletes"]] == ["P9001"]
    pg_session.add(_link("nfl", "player", "FP1", "espn:P9001", status="rejected"))
    pg_session.commit()
    cache_mod.clear_all()
    _route_clean()
    fb.body = _box("FG1", _ath("FP1", "Zed Quarterback"))
    result = await gw.boxscore("9001")
    assert result.unmapped == 1
    assert result.body["homeTeam"]["categories"][0]["athletes"] == []


@pytest.mark.asyncio
async def test_summary_leader_team_resolves_through_the_body_sides_nba(fb, pg_session):
    """WR-01 (iteration 2): a summary leader's `team` abbreviation is matched to the same body's
    awayTeam.abbreviation, then mapped through that side's ESPN team id (FT2 -> 26). NBA has no
    static table entry for "SEA", so this only works through the body's own sides."""
    _seed_links(pg_session, "nba")
    pg_session.add(Player(espn_id="P26", sport="nba", name="Away Leader",
                          search_name=fold_name("Away Leader"), position_abbr="G",
                          birth_date=BORN, current_team_abbr="SEA", current_team_id="26"))
    pg_session.commit()
    body = _fgame("FG1")
    body.pop("isLive")
    body.update(lastUpdated="n", is_stale=False,
                leaders=[{"athlete_id": "FP-AWAY", "player": "Away Leader", "team": "SEA",
                          "position": "G", "birth_date": "1999-01-02", "category": "Points",
                          "headshot": "https://cdn.fakeprov.test/headshots/FP-AWAY.png"}],
                topPerformers={"scope": "game", "players": [
                    {"id": "FP-AWAY", "name": "Away Leader", "teamId": "FT2", "position": "G",
                     "birth_date": "1999-01-02",
                     "headshot": "https://cdn.fakeprov.test/headshots/FP-AWAY.png"}]})
    fb.body = body
    result = await live_gateway.for_sport("nba").summary("9001")
    assert result.unmapped == 0
    assert [entry["athlete_id"] for entry in result.body["leaders"]] == ["P26"]
    top = result.body["topPerformers"]["players"]
    assert [(p["id"], p["teamId"]) for p in top] == [("P26", "26")]
    # WR-03: no provider headshot (or any provider key) leaves the gateway.
    assert result.body["leaders"][0]["headshot"] is None and top[0]["headshot"] is None
    text = json.dumps(result.body)
    for key in ("FG1", "FT1", "FT2", "FP-AWAY", "fakeprov"):
        assert key not in text


@pytest.mark.asyncio
async def test_box_side_abbreviation_never_used_as_team_link_key(fb, pg_session):
    """WR-01 (iteration 2): a team link keyed by the abbreviation itself is not consulted; the box
    side resolves only through the mapped game's sides."""
    _seed_links(pg_session, "nba")
    pg_session.add(_link("nba", "team", "LAR", "espn:99"))
    pg_session.add(Player(espn_id="P99", sport="nba", name="Wrong Team", search_name=fold_name("Wrong Team"),
                          position_abbr="QB", birth_date=BORN, current_team_abbr="LAR", current_team_id="99"))
    pg_session.commit()
    fb.body = _box("FG1", _ath("FP99", "Wrong Team"))
    result = await live_gateway.for_sport("nba").boxscore("9001")
    assert result.unmapped == 1


# ----------------------------------------------------------------------------- WR-04 read-only match

def _seed_team_links(db, sport="nfl"):
    db.add_all([_link(sport, "team", "FT1", "espn:14"), _link(sport, "team", "FT2", "espn:26")])
    db.commit()


def _seed_new_game(db, espn_id="9100", sport="nfl"):
    db.add(Game(espn_id=espn_id, sport=sport, season=2026, season_type=2, week=1,
                game_date=datetime(2026, 9, 14, 17, 0), home_team_id="14", home_team_abbr="LAR",
                away_team_id="26", away_team_abbr="SEA"))
    db.commit()


def _spy_link_record(monkeypatch):
    calls = []
    real = translate_mod.service.link_record
    monkeypatch.setattr(translate_mod.service, "link_record",
                        lambda db, rec, **k: (calls.append(rec.provider_key), real(db, rec, **k))[1])
    return calls


def test_writes_off_new_exact_game_served_and_nothing_written(fb, pg_session, monkeypatch):
    """WR-04: with request writes off (default) and the fallback on, a new fallback game with a
    single schedule candidate is served under its ESPN id, and no provider_id_links row is written."""
    from fastapi.testclient import TestClient
    import main
    _seed_team_links(pg_session)
    _seed_new_game(pg_session)
    calls = _spy_link_record(monkeypatch)
    before = _links_count(pg_session)
    fb.body = _board(_fgame("FG-NEW", startTime="2026-09-14T17:00:00Z", seasonType=2))
    r = TestClient(main.app).get("/games")
    assert r.status_code == 200
    game = r.json()["games"][0]
    assert game["id"] == "9100" and game["homeTeam"]["id"] == "14" and game["awayTeam"]["id"] == "26"
    assert r.headers["x-live-unmapped"] == "0"
    assert "FG-NEW" not in r.text
    assert calls == [] and _links_count(pg_session) == before


def test_writes_off_unmatched_game_omitted_counted_no_row_and_cached(fb, pg_session, monkeypatch):
    """WR-04: an unmatched game stays omitted and counted, nothing is written, and the 15-minute
    negative cache keeps a repeat request from re-running the game matcher."""
    from fastapi.testclient import TestClient
    import main
    _seed_links(pg_session)
    calls = _spy_link_record(monkeypatch)
    matched = []
    real_mg = cache_mod.matcher.match_game
    monkeypatch.setattr(cache_mod.matcher, "match_game",
                        lambda db, rec: (matched.append(rec.provider_key), real_mg(db, rec))[1])
    before = _links_count(pg_session)
    client = TestClient(main.app)
    for _ in range(2):
        _route_clean()
        fb.body = _board(_fgame("FG1"), _fgame("FG-ORPHAN", startTime="2026-09-14T17:00:00Z",
                                                seasonType=2))
        r = client.get("/games")
        assert [g["id"] for g in r.json()["games"]] == ["9001"]
        assert r.headers["x-live-unmapped"] == "1"
        assert "FG-ORPHAN" not in r.text
    assert matched == ["FG-ORPHAN"]  # second request is a negative-cache hit
    assert calls == [] and _links_count(pg_session) == before


def test_writes_off_unparseable_kickoff_omitted_not_500(fb, pg_session):
    """CR-02 under read-only matching: a "TBD" kickoff drops only that game."""
    from fastapi.testclient import TestClient
    import main
    _seed_links(pg_session)
    before = _links_count(pg_session)
    fb.body = _board(_fgame("FG1"), _fgame("FG-TBD", startTime="TBD", seasonType=2))
    r = TestClient(main.app).get("/games")
    assert r.status_code == 200
    assert [g["id"] for g in r.json()["games"]] == ["9001"]
    assert r.headers["x-live-unmapped"] == "1"
    assert _links_count(pg_session) == before


def test_writes_off_rejected_game_link_is_never_overridden(fb, pg_session):
    """A reviewer's rejected game link wins over a read-only schedule match."""
    from fastapi.testclient import TestClient
    import main
    _seed_team_links(pg_session)
    _seed_new_game(pg_session)
    pg_session.add(_link("nfl", "game", "FG-NEW", "espn:9100", status="rejected"))
    pg_session.commit()
    fb.body = _board(_fgame("FG-NEW", startTime="2026-09-14T17:00:00Z", seasonType=2))
    r = TestClient(main.app).get("/games")
    assert r.json()["games"] == [] and r.headers["x-live-unmapped"] == "1"


def test_writes_off_game_held_by_another_key_is_not_served_twice(fb, pg_session):
    """Read-only mirrors the per-provider unique target: an ESPN game already decided for another
    of this provider's keys is not served for a second key."""
    from fastapi.testclient import TestClient
    import main
    _seed_team_links(pg_session)
    _seed_new_game(pg_session)
    pg_session.add(_link("nfl", "game", "FG-OTHER", "espn:9100"))
    pg_session.commit()
    fb.body = _board(_fgame("FG-NEW", startTime="2026-09-14T17:00:00Z", seasonType=2))
    r = TestClient(main.app).get("/games")
    assert r.json()["games"] == [] and r.headers["x-live-unmapped"] == "1"


def test_seed_flag_does_not_enable_request_writes(fb, pg_session, monkeypatch):
    """WR-04: id_map_seed_enabled controls only the seed job. On its own it writes nothing on the
    request path; matching is still served read-only."""
    from fastapi.testclient import TestClient
    import main
    monkeypatch.setattr(_settings, "id_map_seed_enabled", True)
    _seed_team_links(pg_session)
    _seed_new_game(pg_session)
    calls = _spy_link_record(monkeypatch)
    before = _links_count(pg_session)
    fb.body = _board(_fgame("FG-NEW", startTime="2026-09-14T17:00:00Z", seasonType=2),
                     _fgame("FG-ORPHAN", home="FT2", away="FT1",
                            startTime="2026-10-14T17:00:00Z", seasonType=2))
    r = TestClient(main.app).get("/games")
    assert [g["id"] for g in r.json()["games"]] == ["9100"]
    assert r.headers["x-live-unmapped"] == "1"
    assert calls == [] and _links_count(pg_session) == before


def test_request_writes_on_writes_link_and_review_rows(fb, pg_session, monkeypatch):
    """WR-04: with id_map_request_writes_enabled on (seed flag off), the request path writes the
    auto link and the quarantined review row as before."""
    from fastapi.testclient import TestClient
    import main
    monkeypatch.setattr(_settings, "id_map_request_writes_enabled", True)
    _seed_team_links(pg_session)
    _seed_new_game(pg_session)
    fb.body = _board(_fgame("FG-NEW", startTime="2026-09-14T17:00:00Z", seasonType=2),
                     _fgame("FG-ORPHAN", home="FT2", away="FT1",
                            startTime="2026-10-14T17:00:00Z", seasonType=2))
    r = TestClient(main.app).get("/games")
    assert [g["id"] for g in r.json()["games"]] == ["9100"]
    assert r.headers["x-live-unmapped"] == "1"
    pg_session.expire_all()
    rows = {row.provider_key: row for row in pg_session.execute(select(ProviderIdLink).where(
        ProviderIdLink.entity_type == "game")).scalars()}
    assert rows["FG-NEW"].status == "auto" and rows["FG-NEW"].internal_key == "espn:9100"
    assert rows["FG-ORPHAN"].status == "quarantined" and rows["FG-ORPHAN"].internal_key is None


def test_request_writes_need_the_fallback_switch():
    """The gate is live_fallback_enabled AND id_map_request_writes_enabled (seed flag ignored)."""
    import inspect
    src = inspect.getsource(live_gateway.LiveGateway._run)
    assert "id_map_request_writes_enabled" in src and "id_map_seed_enabled" not in src
    from src.config.settings import Settings
    assert Settings.model_fields["id_map_request_writes_enabled"].default is False
    assert Settings.model_fields["id_map_seed_enabled"].default is False


@pytest.mark.asyncio
async def test_writes_off_new_game_and_exact_player_served_nothing_written(fb, pg_session, monkeypatch):
    """WR-04: a boxscore for a new (no decided link) game maps the game by schedule and the player
    by exact profile, read-only: both served under ESPN ids, zero rows written, clean session."""
    _seed_team_links(pg_session)
    _seed_new_game(pg_session)
    pg_session.add(Player(espn_id="P9100", sport="nfl", name="Zed Quarterback",
                          search_name=fold_name("Zed Quarterback"), position_abbr="QB",
                          birth_date=BORN, current_team_abbr="LAR", current_team_id="14"))
    pg_session.commit()
    calls = _spy_link_record(monkeypatch)
    sessions = []
    real_commit = live_gateway._translate_commit

    def spy_commit(session, *args):
        out = real_commit(session, *args)
        sessions.append((bool(session.new), bool(session.dirty), session.in_transaction()))
        return out

    monkeypatch.setattr(live_gateway, "_translate_commit", spy_commit)
    before = _links_count(pg_session)
    box = _box("FG-NEW", _ath("FP1", "Zed Quarterback"), _ath("FP2", "Nobody Known"))
    box.update(season=2026, seasonType=2, week=1, startTime="2026-09-14T17:00:00Z")
    box["homeTeam"]["id"], box["awayTeam"]["id"] = "FT1", "FT2"
    fb.body = box
    result = await live_gateway.for_sport("nfl").boxscore("9100")
    assert result.body["gameId"] == "9100"
    assert [a["id"] for a in result.body["homeTeam"]["categories"][0]["athletes"]] == ["P9100"]
    assert result.unmapped == 1  # FP2: omitted and counted
    text = json.dumps(result.body)
    for key in ("FG-NEW", "FP1", "FP2", "FT1", "FT2"):
        assert key not in text
    assert calls == [] and _links_count(pg_session) == before
    assert sessions == [(False, False, False)]
