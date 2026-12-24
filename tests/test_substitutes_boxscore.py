"""db_boxscore: per-game nflverse box score derivation and state, no network."""
from datetime import datetime, timezone

import pytest

from src.data import db_boxscore as bx
from src.models import NflverseGame, NflversePlay, NflversePlayer


@pytest.fixture
def lab_db(pg_session):
    try:
        yield pg_session
    finally:
        pg_session.rollback()


GID = "2099_01_LA_KC"
NOW = datetime(2099, 9, 8, tzinfo=timezone.utc)


def _play(pid, posteam, **kw):
    base = dict(game_id=GID, play_id=pid, season=2099, season_type="REG", week=1,
                posteam=posteam, defteam="LA" if posteam == "KC" else "KC")
    base.update(kw)
    return NflversePlay(**base)


def _seed(db, scores=(27, 20), plays=True):
    db.add(NflverseGame(game_id=GID, season=2099, season_type="REG", week=1,
                        home_team="KC", away_team="LA", espn="990001",
                        home_score=scores[0], away_score=scores[1]))
    db.add(NflversePlayer(gsis_id="QB1", name="Pat Quarter", position="QB", espn_id="111"))
    db.add(NflversePlayer(gsis_id="WR1", name="Wide Out", position="WR", espn_id=None))
    if plays:
        db.add_all([
            # completion with TD to WR1
            _play(1, "KC", pass_attempt=1, complete_pass=1, touchdown=1, yards_gained=40,
                  passer_player_id="QB1", passer_player_name="P.Quarter",
                  receiver_player_id="WR1", receiver_player_name="W.Out"),
            # incompletion
            _play(2, "KC", pass_attempt=1, complete_pass=0, yards_gained=0,
                  passer_player_id="QB1", receiver_player_id="WR1"),
            # interception
            _play(3, "KC", pass_attempt=1, complete_pass=0, interception=1, yards_gained=0,
                  passer_player_id="QB1", receiver_player_id="WR1"),
            # sack: nflfastR sets pass_attempt=1 and the passer, but it is never an attempt
            _play(4, "KC", pass_attempt=1, sack=1, yards_gained=-7, passer_player_id="QB1"),
            # QB scramble counts as a rush
            _play(5, "KC", rush_attempt=1, qb_scramble=1, yards_gained=6, rusher_player_id="QB1"),
            # rushing TD, name only on the play (no players row)
            _play(6, "KC", rush_attempt=1, touchdown=1, yards_gained=10,
                  rusher_player_id="RB9", rusher_player_name="R.Back"),
            # two-point attempt excluded everywhere
            _play(7, "KC", pass_attempt=1, complete_pass=1, two_point_attempt=1, yards_gained=2,
                  passer_player_id="QB1", receiver_player_id="WR1"),
            # fumble lost
            _play(8, "KC", rush_attempt=1, fumble_lost=1, yards_gained=3, rusher_player_id="RB9"),
            # fumble returned for a defensive TD: a carry and a turnover, not a rushing TD
            _play(10, "KC", rush_attempt=1, fumble_lost=1, touchdown=1, yards_gained=0,
                  rusher_player_id="RB9"),
            # other team (stored as LA, normalised to LAR)
            _play(9, "LA", rush_attempt=1, yards_gained=5, rusher_player_id="RB7",
                  rusher_player_name="L.Runner"),
        ])
    db.flush()


def _state(db):
    return bx.nfl_boxscore_state(db, "990001", NOW)


def _cat(team, name):
    return next(c for c in team["categories"] if c["name"] == name)


def test_derived_counts(lab_db):
    _seed(lab_db)
    st, body = _state(lab_db)
    assert st == "published"
    home = body["homeTeam"]
    p = _cat(home, "passing")
    assert p["labels"] == ["C/ATT", "YDS", "TD", "INT"]
    assert p["athletes"][0]["stats"] == {"C/ATT": "1/3", "YDS": 40, "TD": 1, "INT": 1}
    r = _cat(home, "rushing")
    by = {a["name"]: a["stats"] for a in r["athletes"]}
    assert by["R.Back"] == {"CAR": 3, "YDS": 13, "AVG": "4.3", "TD": 1}
    assert by["Pat Quarter"] == {"CAR": 1, "YDS": 6, "AVG": "6.0", "TD": 0}
    assert [a["name"] for a in r["athletes"]] == ["R.Back", "Pat Quarter"]
    rc = _cat(home, "receiving")
    assert rc["athletes"][0]["stats"] == {"REC": 1, "TGT": 3, "YDS": 40, "TD": 1}


def test_espn_id_bridge(lab_db):
    _seed(lab_db)
    _, body = _state(lab_db)
    home = body["homeTeam"]
    qb = _cat(home, "passing")["athletes"][0]
    assert qb["id"] == "111" and qb["position"] == "QB" and qb["name"] == "Pat Quarter"
    wr = _cat(home, "receiving")["athletes"][0]
    assert wr["id"] is None and wr["name"] == "Wide Out"
    rb = next(a for a in _cat(home, "rushing")["athletes"] if a["name"] == "R.Back")
    assert rb["id"] is None and rb["position"] is None


def test_totals_row(lab_db):
    _seed(lab_db)
    _, body = _state(lab_db)
    home = body["homeTeam"]
    assert _cat(home, "rushing")["totals"] == {"CAR": 4, "YDS": 19, "AVG": "4.8", "TD": 1}
    assert _cat(home, "passing")["totals"] == {"C/ATT": "1/3", "YDS": 40, "TD": 1, "INT": 1}
    assert _cat(home, "receiving")["totals"] == {"REC": 1, "TGT": 3, "YDS": 40, "TD": 1}


def test_team_stats(lab_db):
    _seed(lab_db)
    _, body = _state(lab_db)
    stats = {s["label"]: s["value"] for s in body["homeTeam"]["teamStats"]}
    # Passing/Total Yards are net of the 7-yard sack; the fumble-return TD adds a turnover.
    assert stats == {"Total Yards": "52", "Passing Yards": "33", "Rushing Yards": "19", "Turnovers": "3"}
    away = body["awayTeam"]
    assert away["team"] == "LAR" and _cat(away, "rushing")["athletes"][0]["name"] == "L.Runner"
    assert [t["team"] for t in body["teams"]] == ["LAR", "KC"]


def test_nflverse_box_state_published(lab_db):
    from main import BoxScoreResponse
    _seed(lab_db)
    st, body = _state(lab_db)
    assert st == "published"
    resp = BoxScoreResponse.model_validate(body)
    assert resp.gameId == "990001" and resp.homeTeam.team == "KC"


def test_in_progress_pending(lab_db):
    _seed(lab_db, scores=(None, None))
    st, body = _state(lab_db)
    assert st == "pending" and body["teams"] == []


def test_not_published_empty(lab_db):
    _seed(lab_db, plays=False)
    st, body = _state(lab_db)
    assert st == "unpublished"
    assert body["homeTeam"] == {"team": "KC", "categories": [], "teamStats": []}


def test_unknown(lab_db):
    assert bx.nfl_boxscore_state(lab_db, "nope", NOW) == ("unknown", None)


def test_empty_boxscore_shape():
    b = bx.empty_boxscore("1", "KC", "LAR", NOW)
    assert set(b) == {"gameId", "teams", "homeTeam", "awayTeam", "lastUpdated"}
    assert b["teams"] == [] and b["awayTeam"]["team"] == "LAR"


def _gateway_box(lab_db, gid, espn_exc=None):
    import asyncio
    from sqlalchemy.orm import sessionmaker
    import src.core.database as database
    from src.data import live_gateway
    calls = []

    async def rec(self, *a, **k):
        calls.append(1)
        if espn_exc is not None:
            raise espn_exc
        raise AssertionError("ESPN called")

    gw = live_gateway.LiveGateway
    orig, orig_box, orig_sl = gw._run, gw._boxscore_espn, database.SessionLocal
    gw._run = rec
    gw._boxscore_espn = rec
    database.SessionLocal = sessionmaker(bind=lab_db.get_bind())
    try:
        return asyncio.run(live_gateway.for_sport("nfl").boxscore(gid)), calls
    finally:
        gw._run, gw._boxscore_espn, database.SessionLocal = orig, orig_box, orig_sl


def test_nflverse_box_when_espn_down(lab_db):
    _seed(lab_db)
    lab_db.commit()
    res, calls = _gateway_box(lab_db, "990001")
    assert res.source == "nflverse" and res.freshness == "fresh" and calls == []


def test_pending_box_route_no_store(lab_db):
    from src.providers.base import CapabilityUnavailable
    _seed(lab_db, scores=(None, None))
    lab_db.commit()
    res, calls = _gateway_box(lab_db, "990001", CapabilityUnavailable("down"))
    assert res.source == "nflverse" and res.freshness == "stale" and res.body["teams"] == []
    assert calls == [1]


def test_unpublished_final_box_no_espn(lab_db):
    _seed(lab_db, plays=False)
    lab_db.commit()
    res, calls = _gateway_box(lab_db, "990001")
    assert res.source == "nflverse" and res.freshness == "stale"
    assert res.body["homeTeam"]["categories"] == []
    assert calls == []
