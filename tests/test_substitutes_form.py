"""db_substitutes readers: as-of-kickoff form, record, venue, odds, no network."""
from datetime import datetime, timezone

import httpx
import pytest

from src.data import db_substitutes as sub
from src.models import GameOdds, NflverseGame


@pytest.fixture
def lab_db(pg_session):
    try:
        yield pg_session
    finally:
        pg_session.rollback()


def _g(game_id, season, week, home, away, scores=None, *, espn=None, st="REG", stadium=None, kickoff=None):
    return NflverseGame(
        game_id=game_id, season=season, season_type=st, week=week,
        gameday=datetime(season, 9, 1) if week is None else datetime(season, 9, min(week, 28)),
        home_team=home, away_team=away, espn=espn, stadium_id=stadium, kickoff_utc=kickoff,
        home_score=None if scores is None else scores[0],
        away_score=None if scores is None else scores[1])


def _seed(db):
    db.add_all([
        _g("2023_18_KC_DEN", 2023, 18, "KC", "DEN", (10, 24)),            # prior season, a loss
        _g("2024_01", 2024, 1, "KC", "BAL", (27, 20), espn="401"),         # W home
        _g("2024_02", 2024, 2, "CIN", "KC", (25, 26)),                      # W away
        _g("2024_03", 2024, 3, "KC", "ATL", (22, 17)),                      # W
        _g("2024_04", 2024, 4, "LA", "KC", (20, 20)),                       # T away vs LA
        _g("2024_05", 2024, 5, "KC", "NO", (13, 14), espn="405", stadium="KAN00"),  # target, L
        _g("2024_06", 2024, 6, "KC", "SF", (30, 10)),                       # later, excluded
        _g("2024_07", 2024, 7, "WAS", "KC", None),                          # not final
    ])
    db.commit()


def _target(db):
    return sub.get_nfl_game(db, "405")


def test_last_five_as_of_kickoff(lab_db):
    _seed(lab_db)
    out = sub.nfl_last_five(lab_db, _target(lab_db), "KC")
    assert [e["opponent"] for e in out] == ["LAR", "ATL", "CIN", "BAL", "DEN"]   # newest first, LA normalised
    assert out[0] == {"result": "T", "score": "20-20", "atVs": "@", "opponent": "LAR"}
    assert out[1] == {"result": "W", "score": "22-17", "atVs": "vs", "opponent": "ATL"}
    assert out[2]["atVs"] == "@" and out[2]["score"] == "26-25"
    assert "NO" not in [e["opponent"] for e in out] and "SF" not in [e["opponent"] for e in out]
    assert len(out) == 5                                                       # crosses the season boundary


def test_last_five_caps_at_five_and_variants(lab_db):
    _seed(lab_db)
    g = sub.get_nfl_game(lab_db, "405")
    assert len(sub.nfl_last_five(lab_db, g, "KC")) == 5
    # LAR resolves the stored "LA" code
    assert sub.nfl_last_five(lab_db, g, "LAR")[0]["opponent"] == "KC"


def test_last_five_crosses_relocation(lab_db):
    """WR-04: a window crossing the OAK->LV move still finds the team's OAK games."""
    lab_db.add_all([
        _g("2019_17_OAK_DEN", 2019, 17, "DEN", "OAK", (16, 15)),
        _g("2020_01_LV_CAR", 2020, 1, "CAR", "LV", (30, 34)),
        _g("2020_02_LV_NO", 2020, 2, "LV", "NO", (34, 24), espn="902"),
    ])
    lab_db.commit()
    out = sub.nfl_last_five(lab_db, sub.get_nfl_game(lab_db, "902"), "LV")
    assert [(e["result"], e["opponent"]) for e in out] == [("W", "CAR"), ("L", "DEN")]


def test_record_excludes_self_and_counts_ties(lab_db):
    _seed(lab_db)
    assert sub.nfl_record(lab_db, _target(lab_db), "KC") == "3-0-1"
    assert sub.nfl_record(lab_db, _target(lab_db), "LAR") == "0-0-1"


def test_record_zero_in_week_one(lab_db):
    _seed(lab_db)
    assert sub.nfl_record(lab_db, sub.get_nfl_game(lab_db, "401"), "KC") == "0-0"


def test_venue(lab_db):
    _seed(lab_db)
    assert sub.nfl_venue_name(_target(lab_db)) == "GEHA Field at Arrowhead Stadium"
    assert sub.nfl_venue_name(sub.get_nfl_game(lab_db, "401")) is None
    assert sub.nfl_venue_name(_g("x", 2024, 1, "A", "B", stadium="ZZZ99")) is None


def test_get_nfl_game_unknown(lab_db):
    assert sub.get_nfl_game(lab_db, "nope") is None


def test_team_form(lab_db):
    _seed(lab_db)
    f = sub.nfl_team_form(lab_db, "KC")
    # latest 5 finals: wk6 W30-10, wk5 L13-14, wk4 T20-20, wk3 W, wk2 W (WR-05: ties reported as W-L-T)
    assert f["last5"] == "3-1-1"
    assert f["streak"] == "W1"
    assert f["avg_pts_for"] == round((30 + 13 + 20 + 22 + 26) / 5, 1)
    assert f["differential"] == round((30 + 13 + 20 + 22 + 26 - 10 - 14 - 20 - 17 - 25) / 5, 1)
    assert f["is_stale"] is False and f["last_updated"]


def test_team_form_tie_ends_streak(lab_db):
    """WR-05: a tie is neither a win nor a loss and ends the streak; latest tie reads T1."""
    lab_db.add_all([
        _g("2024_01", 2024, 1, "KC", "BAL", (20, 17)),
        _g("2024_02", 2024, 2, "KC", "CIN", (20, 20)),
        _g("2024_03", 2024, 3, "KC", "ATL", (24, 21)),
    ])
    lab_db.commit()
    f = sub.nfl_team_form(lab_db, "KC")
    assert f["last5"] == "2-0-1" and f["streak"] == "W1"
    lab_db.add(_g("2024_04", 2024, 4, "KC", "NO", (10, 10)))
    lab_db.commit()
    f = sub.nfl_team_form(lab_db, "KC")
    assert f["last5"] == "2-0-2" and f["streak"] == "T1"


def test_team_form_empty(lab_db):
    f = sub.nfl_team_form(lab_db, "KC")
    assert f["last5"] == "N/A" and f["avg_pts_for"] is None and f["streak"] == "N/A"


def test_fetched_at_tz(lab_db):
    assert sub.read_game_odds(lab_db, "405", "nfl") is None
    lab_db.add(GameOdds(game_id="405", sport="nfl", spread=-3.5, total=45.5, source="x",
                        fetched_at=datetime(2024, 10, 1, 12, 0)))
    lab_db.commit()
    row = sub.read_game_odds(lab_db, "405", "nfl")
    assert row["fetched_at"].endswith("+00:00") and row["spread"] == -3.5 and row["source"] == "x"


def test_readers_make_no_network_calls(lab_db, monkeypatch):
    calls = []
    monkeypatch.setattr(httpx.Client, "send", lambda self, *a, **k: calls.append("sync"))
    monkeypatch.setattr(httpx.AsyncClient, "send", lambda self, *a, **k: calls.append("async"))
    from src.providers.espn import transport
    monkeypatch.setattr(transport, "get_json", lambda *a, **k: calls.append("get_json"))
    _seed(lab_db)
    g = _target(lab_db)
    sub.read_game_odds(lab_db, "405", "nfl")
    sub.nfl_last_five(lab_db, g, "KC")
    sub.nfl_record(lab_db, g, "KC")
    sub.nfl_venue_name(g)
    sub.nfl_team_form(lab_db, "KC")
    sub.nfl_summary(lab_db, "405", datetime(2024, 10, 1, tzinfo=timezone.utc))
    assert calls == []
