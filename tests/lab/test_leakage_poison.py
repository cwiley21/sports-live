"""The central R-07 test: nothing known only AFTER a game's as_of may change that game's features.

Build features for one 2024 week-2 game on the seed league, with a forecast and two odds snapshots on each
side of as_of. Then overwrite everything that was not knowable at as_of (its own and later results, plays,
team-game rows, closing lines, late forecasts, late odds, rating fits for later weeks, and the stored fit for
its own week so it is refitted on the poisoned data) and rebuild. Every catalog feature, and its provenance,
must be identical. The reverse check poisons a game BEFORE the target and shows the features DO change, so
the test is known to be able to fail.
"""
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
from sqlalchemy import text

from src.lab.baselines.market import no_vig_home
from src.lab.pregame.build import build_pregame_features
from src.lab.pregame.catalog import CATALOG
from src.lab.ratings import store
from src.models import Player, PlayerStatusSnapshot
from tests.lab._league import kickoff_for, seed_league
from tests.lab._pregame_helpers import add_forecast, add_odds, add_stats

G = "2024_02_CCC_AAA"
STADIUM = {"AAA": "SEA00", "BBB": "NYC01", "CCC": "DEN00", "DDD": "MIA00"}
BUILD = dict(include_market=True, fit_missing=True, rating_min_plays=100)


@pytest.fixture(autouse=True)
def _low_points_min_games(monkeypatch):
    from src.lab.ratings import points_total
    monkeypatch.setattr(points_total, "MIN_GAMES", 5)


def setup(db):
    ns = seed_league(db)
    for team, stadium in STADIUM.items():  # real venues so travel and time-zone features are not NaN
        db.execute(text("UPDATE nflverse_games SET stadium_id = :s WHERE home_team = :t"), {"s": stadium, "t": team})
    espn = ns.espn[G]
    kickoff = kickoff_for(2024, 2)
    as_of = kickoff - timedelta(minutes=60)
    add_forecast(db, G, "T-24h", kickoff - timedelta(hours=24), temp_f=60.0, wind_mph=5.0, precip_prob=10.0)
    add_forecast(db, G, "T-3h", as_of + timedelta(minutes=30), temp_f=20.0, wind_mph=25.0, precip_prob=90.0)
    naive_as_of = as_of.replace(tzinfo=None)
    add_odds(db, espn, naive_as_of - timedelta(days=3), -150, 130)
    add_odds(db, espn, naive_as_of + timedelta(minutes=5), -900, 600)
    # availability baseline: a home QB out and an away player questionable, both captured before as_of
    pids = {}
    for team, pos in (("AAA", "QB"), ("CCC", "WR")):
        p = Player(espn_id=f"7{team}", sport="nfl", name=team, current_team_abbr=team, position_abbr=pos)
        db.add(p)
        db.flush()
        pids[team] = (p.id, pos)
    for team, status in (("AAA", "Out"), ("CCC", "Questionable")):
        db.add(PlayerStatusSnapshot(snapshot_at=as_of - timedelta(hours=3), label="T-3h", game_id=espn,
                                    player_id=pids[team][0], injury_status=status, roster_status="active",
                                    team_abbr=team, position_abbr=pids[team][1]))
    db.commit()
    store.ensure_fit(db, 2024, 3, min_plays=100)  # a stored fit for a LATER week (trained on weeks up to 2)
    return ns, kickoff, as_of


def feature_keys():
    return [k for k, d in CATALOG.items() if d.sport == "nfl"]


def build(db):
    db.commit()
    features, prov = build_pregame_features(db, game_ids=[G], **BUILD)
    return features, prov


def poison_everything_after(db, ns, kickoff, as_of):
    k = {"k": kickoff}
    db.execute(text("UPDATE nflverse_games SET home_score = 100, away_score = 0, spread_line = -40, "
                    "home_spread = 40, total_line = 99, home_moneyline = -5000, away_moneyline = 3000 "
                    "WHERE kickoff_utc >= :k"), k)
    db.execute(text("UPDATE nflverse_plays SET epa = 999.0 WHERE game_id IN "
                    "(SELECT game_id FROM nflverse_games WHERE kickoff_utc >= :k)"), k)
    db.execute(text("UPDATE nflverse_team_game SET sum_epa = 9999.0, sum_succ = 999.0, sum_pass_oe = 999.0, "
                    "expl = 99, rz_td = 99, pace_sec = 9999.0, npace_sec = 9999.0, sacks = 99, turnovers = 99 "
                    "WHERE game_id IN (SELECT game_id FROM nflverse_games WHERE kickoff_utc >= :k)"), k)
    for gid in ns.unplayed_ids:  # week 3 gets garbage results and stats too
        fx = next(f for f in ns.fixtures if f["game_id"] == gid)
        for team, opp in ((fx["home"], fx["away"]), (fx["away"], fx["home"])):
            add_stats(db, gid, team, opp, 2024, 3, off=(9999.0, 65), deff=(-9999.0, 65))
    # weather and odds history are append-only by convention or trigger; lift the trigger for the test only
    db.execute(text("ALTER TABLE weather_forecasts DISABLE TRIGGER weather_forecasts_no_mutation"))
    try:
        db.execute(text("UPDATE weather_forecasts SET temp_f = 999, wind_mph = 999, precip_prob = 100 "
                        "WHERE game_id = :g AND available_at >= :a"), {"g": G, "a": as_of})
    finally:
        db.execute(text("ALTER TABLE weather_forecasts ENABLE TRIGGER weather_forecasts_no_mutation"))
    # status snapshots are insert-only, so the poison is new rows at and after as_of with extreme statuses
    espn = ns.espn[G]
    for i, (team, at) in enumerate((("AAA", as_of), ("CCC", as_of), ("CCC", as_of + timedelta(minutes=20)),
                                    ("AAA", as_of + timedelta(hours=1)))):
        p = Player(espn_id=f"6{i}", sport="nfl", name=f"X{i}", current_team_abbr=team, position_abbr="QB")
        db.add(p)
        db.flush()
        db.add(PlayerStatusSnapshot(snapshot_at=at, label=f"P{i}", game_id=espn, player_id=p.id,
                                    injury_status="Out", roster_status="ir", team_abbr=team, position_abbr="QB"))
    extra = db.execute(text("SELECT id FROM players WHERE espn_id = '7AAA'")).scalar_one()
    db.add(PlayerStatusSnapshot(snapshot_at=as_of, label="P9", game_id=espn, player_id=extra,
                                injury_status=None, roster_status="active", team_abbr="AAA", position_abbr="QB"))
    db.execute(text("UPDATE game_odds_history SET home_ml_odds = 500, away_ml_odds = -700 "
                    "WHERE fetched_at >= :a"), {"a": as_of.replace(tzinfo=None)})
    # fits for later weeks get garbage; the fit for the target's own week is deleted so it is refitted
    db.execute(text("UPDATE rating_values SET off_value = 500, def_value = -500 WHERE fit_id IN "
                    "(SELECT id FROM rating_fits WHERE season = 2024 AND week > 2)"))
    db.execute(text("UPDATE rating_fits SET params_json = jsonb_set(params_json, '{a}', '1000') "
                    "WHERE season = 2024 AND week > 2"))
    db.execute(text("DELETE FROM rating_fits WHERE season = 2024 AND week = 2"))
    db.commit()


def test_baseline_has_a_value_for_every_catalog_feature(lab_db):
    ns, kickoff, as_of = setup(lab_db)
    features, prov = build(lab_db)
    row = features.loc[G]
    assert row[feature_keys()].notna().all(), row[feature_keys()][row[feature_keys()].isna()]
    assert row["wx_temp_f"] == 60.0                       # the T-24h forecast, because the T-3h one is late
    assert row["opening_home_no_vig"] == pytest.approx(no_vig_home(-150, 130))  # the snapshot before as_of
    assert (prov.loc[G, feature_keys()].dropna() < pd.Timestamp(as_of)).all()


def test_poisoning_everything_after_as_of_leaves_the_target_row_identical(lab_db):
    ns, kickoff, as_of = setup(lab_db)
    before, prov_before = build(lab_db)
    poison_everything_after(lab_db, ns, kickoff, as_of)
    after, prov_after = build(lab_db)
    pd.testing.assert_frame_equal(before, after)
    pd.testing.assert_frame_equal(prov_before, prov_after)
    assert before.loc[G, feature_keys()].notna().all()


def test_poisoning_a_game_before_the_target_does_change_the_features(lab_db):
    # proves the test above can fail. Only AAA's week-1 game is changed (the league is symmetric, so changing
    # both week-1 games would move AAA and CCC equally and leave their difference unchanged).
    ns, kickoff, as_of = setup(lab_db)
    before, _ = build(lab_db)
    prior = "2024_01_AAA_BBB"
    lab_db.execute(text("UPDATE nflverse_games SET home_score = 3, away_score = 60 WHERE game_id = :g"), {"g": prior})
    lab_db.execute(text("UPDATE nflverse_plays SET epa = -5.0 WHERE game_id = :g"), {"g": prior})
    lab_db.execute(text("UPDATE nflverse_team_game SET sum_epa = -400.0 WHERE game_id = :g"), {"g": prior})
    lab_db.execute(text("DELETE FROM rating_fits WHERE season = 2024 AND week = 2"))
    lab_db.commit()
    after, _ = build(lab_db)
    for key in ("elo_diff", "roll_off_epa_l5_diff", "roll_def_epa_l5_diff", "matchup_margin_pred"):
        assert before.loc[G, key] != pytest.approx(after.loc[G, key]), key
    with pytest.raises(AssertionError):
        pd.testing.assert_frame_equal(before, after)
