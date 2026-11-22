import pytest

import main
from src.core import parlay
from src.models import ParlayLeg, Prediction, User

from tests.test_mlb_picks import _mlb_game, _picks_made, env  # noqa: F401


def _game(gid, hours=3, **kw):
    g = _mlb_game(gid, hours=hours, **kw)
    g["homeTeam"] = {"abbreviation": "HOM"}
    g["awayTeam"] = {"abbreviation": "AWY"}
    g["name"] = "Away at Home"
    return g


BASE_ODDS = dict(
    home_ml_odds=-150, away_ml_odds=130, spread=-3.0, spread_odds=-110,
    total=45.5, over_odds=-105, under_odds=-115, source="fake", fetched_at=None,
)


@pytest.fixture
def pe(env, monkeypatch):
    client, Session, games = env
    odds = {}

    async def fake_odds(game_id, sport):
        return odds.get((sport, game_id))

    monkeypatch.setattr(main.odds_data, "fetch_espn_game_odds", fake_odds)

    def add(sport, gid, **over):
        games[(sport, gid)] = _game(gid)
        odds[(sport, gid)] = {**BASE_ODDS, **over}

    return client, Session, games, odds, add


def leg(sport, gid, market, pick, line, odds):
    return {"sport": sport, "game_id": gid, "market": market, "pick": pick, "line": line, "odds": odds}


def counts(Session):
    db = Session()
    n = (db.query(Prediction).count(), db.query(ParlayLeg).count())
    db.close()
    return n


def test_three_sports_happy_path(pe):
    client, Session, games, odds, add = pe
    for sport in ("nfl", "nba", "mlb"):
        add(sport, "1")
    body = {"wager_amount": 100, "legs": [
        leg("nfl", "1", "spread", "AWY", 3.0, -110),
        leg("nba", "1", "moneyline", "HOM", None, -150),
        leg("mlb", "1", "over_under", "OVER", 45.5, -105),
    ]}
    r = client.post("/parlays", json=body)
    assert r.status_code == 200, r.text
    d = 1 + 100 / 110
    d_total = round(round(d, 6) * round(1 + 100 / 150, 6) * round(1 + 100 / 105, 6), 6)
    db = Session()
    pred = db.query(Prediction).one()
    assert pred.prediction_type == "parlay" and pred.sport == "mixed"
    assert pred.payout_multiplier == round(d_total - 1, 6)
    assert pred.parlay_decimal_placed == d_total
    legs = {l.sport: l for l in db.query(ParlayLeg).all()}
    assert len(legs) == 3
    assert legs["nfl"].line == -3.0  # away +3 shown -> home -3 stored
    assert legs["nba"].line is None and legs["mlb"].line == 45.5
    db.close()
    assert _picks_made(Session) == 1


def test_same_game_haircut(pe):
    client, Session, games, odds, add = pe
    add("nfl", "1")
    body = {"wager_amount": 50, "legs": [
        leg("nfl", "1", "moneyline", "HOM", None, -150),
        leg("nfl", "1", "spread", "HOM", -3.0, -110),
    ]}
    r = client.post("/parlays", json=body)
    assert r.status_code == 200, r.text
    expected = parlay.combined_decimal([
        ("nfl:1", round(parlay.american_to_decimal(-150), 6)),
        ("nfl:1", round(parlay.american_to_decimal(-110), 6)),
    ])
    db = Session()
    pred = db.query(Prediction).one()
    assert pred.parlay_decimal_placed == expected
    raw = parlay.american_to_decimal(-150) * parlay.american_to_decimal(-110)
    assert expected == pytest.approx(raw * 0.8, abs=1e-5)
    db.close()


def _two_game(add):
    add("nfl", "1")
    add("nba", "2")


@pytest.mark.parametrize("legs", [
    [("moneyline", "HOM", None, -150), ("moneyline", "AWY", None, 130)],
    [("over_under", "OVER", 45.5, -105), ("over_under", "UNDER", 45.5, -115)],
    [("moneyline", "HOM", None, -150), ("moneyline", "HOM", None, -150)],
])
def test_conflicting_legs_rejected(pe, legs):
    client, Session, games, odds, add = pe
    add("nfl", "1")
    body = {"wager_amount": 10, "legs": [leg("nfl", "1", m, p, l, o) for m, p, l, o in legs]}
    assert client.post("/parlays", json=body).status_code == 400
    assert counts(Session) == (0, 0)


def test_leg_count_bounds(pe):
    client, Session, games, odds, add = pe
    add("nfl", "1")
    one = [leg("nfl", "1", "moneyline", "HOM", None, -150)]
    assert client.post("/parlays", json={"wager_amount": 10, "legs": one}).status_code == 400
    eleven = []
    for i in range(11):
        add("nfl", str(i))
        eleven.append(leg("nfl", str(i), "moneyline", "HOM", None, -150))
    assert client.post("/parlays", json={"wager_amount": 10, "legs": eleven}).status_code == 400
    assert counts(Session) == (0, 0)


def test_unknown_market_rejected(pe):
    client, Session, games, odds, add = pe
    _two_game(add)
    body = {"wager_amount": 10, "legs": [
        leg("nfl", "1", "player_prop", "HOM", None, -150),
        leg("nba", "2", "moneyline", "HOM", None, -150),
    ]}
    assert client.post("/parlays", json=body).status_code == 400
    assert counts(Session) == (0, 0)


def test_started_game_rejects_whole_parlay(pe):
    """PREGAME-FALLBACK TEST: the fake game has a past startTime and no status state, so
    _game_phase returns pregame and the legacy _assert_game_not_started path rejects it; it does
    NOT cover a live game."""
    client, Session, games, odds, add = pe
    _two_game(add)
    games[("nba", "2")] = _game("2", hours=-1)
    body = {"wager_amount": 10, "legs": [
        leg("nfl", "1", "moneyline", "HOM", None, -150),
        leg("nba", "2", "moneyline", "HOM", None, -150),
    ]}
    assert client.post("/parlays", json=body).status_code == 400
    assert counts(Session) == (0, 0)


def _three(add):
    for sport, gid in (("nfl", "1"), ("nba", "2"), ("mlb", "3")):
        add(sport, gid)
    return {"wager_amount": 20, "legs": [
        leg("nfl", "1", "moneyline", "HOM", None, -150),
        leg("nba", "2", "spread", "HOM", -3.0, -110),
        leg("mlb", "3", "over_under", "UNDER", 45.5, -115),
    ]}


def test_moved_odds_409_then_resend(pe):
    client, Session, games, odds, add = pe
    body = _three(add)
    odds[("nba", "2")]["spread_odds"] = -120
    r = client.post("/parlays", json=body)
    assert r.status_code == 409, r.text
    moved = r.json()["error"]["moved"]
    assert len(moved) == 1
    m = moved[0]
    assert (m["sport"], m["old_odds"], m["new_odds"]) == ("nba", -110, -120)
    assert counts(Session) == (0, 0)
    body["legs"][1]["odds"] = -120
    assert client.post("/parlays", json=body).status_code == 200
    assert counts(Session) == (1, 3)


def test_moved_line_409(pe):
    client, Session, games, odds, add = pe
    body = _three(add)
    odds[("nfl", "1")]["total"] = 46.5
    odds[("mlb", "3")]["total"] = 46.5
    r = client.post("/parlays", json=body)
    assert r.status_code == 409
    moved = r.json()["error"]["moved"]
    assert [x["sport"] for x in moved] == ["mlb"]
    assert moved[0]["old_line"] == 45.5 and moved[0]["new_line"] == 46.5
    assert counts(Session) == (0, 0)


def test_stake_checks(pe):
    client, Session, games, odds, add = pe
    body = _three(add)
    body["wager_amount"] = 1_000_000
    assert client.post("/parlays", json=body).status_code == 400
    body["wager_amount"] = 0
    assert client.post("/parlays", json=body).status_code == 400
    body["wager_amount"] = -5
    assert client.post("/parlays", json=body).status_code == 400
    assert counts(Session) == (0, 0)


def test_non_positive_balance_rejected(pe):
    client, Session, games, odds, add = pe
    body = _three(add)
    assert client.post("/parlays", json={**body, "wager_amount": 1}).status_code == 200
    db = Session()
    user = db.query(User).first()
    br = main.get_or_create_bankroll(db, user)
    br.current_balance = 0
    db.commit()
    db.close()
    r = client.post("/parlays", json={**body, "wager_amount": 1})
    assert r.status_code == 400
    assert counts(Session) == (1, 3)


def test_odds_unavailable_400(pe):
    client, Session, games, odds, add = pe
    body = _three(add)
    odds[("nba", "2")] = None
    r = client.post("/parlays", json=body)
    assert r.status_code == 400 and "Odds not available" in r.text
    assert counts(Session) == (0, 0)


def test_mlb_spring_training_and_non_club_rejected(pe):
    client, Session, games, odds, add = pe
    body = _three(add)
    games[("mlb", "3")] = _game("3", season_type=1)
    assert client.post("/parlays", json=body).status_code == 400
    games[("mlb", "3")] = _game("3", club=False)
    assert client.post("/parlays", json=body).status_code == 400
    assert counts(Session) == (0, 0)
