"""Weather features read stored FORECASTS only; observed game-day weather can never be a source (R-04)."""
from datetime import timedelta

import pandas as pd
import pytest

from src.lab.pregame.build import build_pregame_features
from src.lab.pregame.catalog import CATALOG
from src.models import NflverseGame
from tests.lab._league import kickoff_for
from tests.lab._pregame_helpers import add_forecast, add_game


def test_weather_value_features_read_only_forecast_columns():
    for key in ("wx_temp_f", "wx_wind_mph", "wx_precip_prob"):
        assert CATALOG[key].sources and all(s.startswith("weather_forecasts.") for s in CATALOG[key].sources), key


def test_wx_indoor_reads_only_schedule_roof_facts():
    # The roof is a schedule fact (known before the season), not a forecast: it is the one wx_ feature
    # whose sources are not weather_forecasts columns.
    assert set(CATALOG["wx_indoor"].sources) == {"nflverse_games.roof", "nflverse_games.stadium_id"}


def test_no_wx_feature_references_observed_weather():
    for key, d in CATALOG.items():
        if key.startswith("wx_"):
            assert "nflverse_games.temp" not in d.sources and "nflverse_games.wind" not in d.sources, key


def test_nflverse_game_has_no_observed_weather_columns():
    assert not hasattr(NflverseGame, "temp") and not hasattr(NflverseGame, "wind")


# ---- dynamic half: the builder only reads forecasts that were available before as_of ---------------------

WX = ["wx_temp_f", "wx_wind_mph", "wx_precip_prob", "wx_indoor"]
KICK = kickoff_for(2024, 5)
AS_OF = KICK - timedelta(minutes=60)


def build_one(db, gid):
    db.commit()
    features, prov = build_pregame_features(db, game_ids=[gid], feature_keys=WX)
    return features.loc[gid], prov.loc[gid]


def game(db, gid="2024_05_AAA_BBB", roof="outdoors", stadium="DEN00", season=2024, week=5):
    add_game(db, gid, season, week, "BBB", "AAA", roof=roof, stadium_id=stadium)
    return gid


def test_a_forecast_available_after_as_of_is_ignored_and_one_before_is_used(lab_db):
    gid = game(lab_db)
    add_forecast(lab_db, gid, "T-3h", AS_OF + timedelta(minutes=1), temp_f=1.0)
    row, prov = build_one(lab_db, gid)
    assert row[["wx_temp_f", "wx_wind_mph", "wx_precip_prob"]].isna().all() and prov["wx_temp_f"] is pd.NaT
    assert row["wx_indoor"] == 0.0
    add_forecast(lab_db, gid, "T-24h", KICK - timedelta(hours=24), temp_f=41.0, wind_mph=12.0, precip_prob=30.0)
    row, prov = build_one(lab_db, gid)
    assert (row["wx_temp_f"], row["wx_wind_mph"], row["wx_precip_prob"]) == (41.0, 12.0, 30.0)
    assert prov["wx_temp_f"] == pd.Timestamp(KICK - timedelta(hours=24))


def test_a_forecast_available_exactly_at_as_of_is_excluded(lab_db):
    gid = game(lab_db)
    add_forecast(lab_db, gid, "T-3h", AS_OF, temp_f=33.0)
    row, _ = build_one(lab_db, gid)
    assert pd.isna(row["wx_temp_f"])


def test_t_minus_3h_beats_t_minus_24h_when_both_qualify(lab_db):
    gid = game(lab_db)
    add_forecast(lab_db, gid, "hist", KICK - timedelta(days=2), temp_f=10.0)
    add_forecast(lab_db, gid, "T-24h", KICK - timedelta(hours=24), temp_f=20.0)
    add_forecast(lab_db, gid, "T-3h", KICK - timedelta(hours=3), temp_f=30.0)
    row, prov = build_one(lab_db, gid)
    assert row["wx_temp_f"] == 30.0 and prov["wx_temp_f"] == pd.Timestamp(KICK - timedelta(hours=3))


def test_historical_stitched_forecast_is_excluded_even_with_an_early_timestamp(lab_db):
    gid = game(lab_db)
    add_forecast(lab_db, gid, "hist", KICK - timedelta(days=2), temp_f=10.0)
    row, prov = build_one(lab_db, gid)
    assert pd.isna(row["wx_temp_f"]) and pd.isna(prov["wx_temp_f"])


@pytest.mark.parametrize("roof,stadium", [("dome", "DET00"), ("closed", "DAL00")])
def test_indoor_games_are_flagged_and_have_nan_weather(lab_db, roof, stadium):
    gid = game(lab_db, roof=roof, stadium=stadium)
    add_forecast(lab_db, gid, "T-3h", KICK - timedelta(hours=3), temp_f=70.0)
    row, _ = build_one(lab_db, gid)
    assert row["wx_indoor"] == 1.0
    assert row[["wx_temp_f", "wx_wind_mph", "wx_precip_prob"]].isna().all()


def test_open_roof_counts_as_exposed(lab_db):
    gid = game(lab_db, roof="open", stadium="DAL00")
    add_forecast(lab_db, gid, "T-3h", KICK - timedelta(hours=3), temp_f=70.0)
    row, _ = build_one(lab_db, gid)
    assert row["wx_indoor"] == 0.0 and row["wx_temp_f"] == 70.0


def test_unknown_roof_and_unknown_venue_is_not_guessed(lab_db):
    gid = game(lab_db, roof=None, stadium="NOWHERE")
    add_forecast(lab_db, gid, "T-3h", KICK - timedelta(hours=3), temp_f=70.0)
    row, _ = build_one(lab_db, gid)
    assert row[WX].isna().all()


def test_seasons_before_2022_have_no_weather_features(lab_db):
    kick = kickoff_for(2021, 5)
    add_game(lab_db, "2021_05_AAA_BBB", 2021, 5, "BBB", "AAA", roof="outdoors", stadium_id="DEN00")
    add_forecast(lab_db, "2021_05_AAA_BBB", "T-3h", kick - timedelta(hours=3), temp_f=70.0)
    row, prov = build_one(lab_db, "2021_05_AAA_BBB")
    assert row[WX].isna().all() and prov.isna().all()
