"""Opening-line market feature: naive UTC odds timestamps, first snapshot, strict as_of (D-09, R-08, review M-9)."""
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from src.lab.baselines.market import no_vig_home
from src.lab.pregame.build import build_pregame_features
from tests.lab._league import kickoff_for
from tests.lab._pregame_helpers import add_game, add_odds

KEY = ["opening_home_no_vig"]
KICK = kickoff_for(2024, 2)                       # 17:00 UTC
AS_OF_NAIVE = (KICK - timedelta(minutes=60)).replace(tzinfo=None)


def seed(db, espn="4202402X"):
    add_game(db, "2024_02_AAA_BBB", 2024, 2, "BBB", "AAA", espn=espn)
    return "2024_02_AAA_BBB"


def build(db, gid, include_market=True):
    db.commit()
    features, prov = build_pregame_features(db, game_ids=[gid], feature_keys=KEY, include_market=include_market)
    return features.loc[gid], prov.loc[gid]


def test_naive_utc_snapshots_compare_with_the_aware_as_of_without_a_type_error(lab_db):
    gid = seed(lab_db)
    add_odds(lab_db, "4202402X", AS_OF_NAIVE - timedelta(hours=30), -150, 130)
    row, prov = build(lab_db, gid)
    assert row["opening_home_no_vig"] == pytest.approx(no_vig_home(-150, 130))
    assert prov["opening_home_no_vig"].tzinfo is not None


def test_the_first_snapshot_is_the_opening_line_not_the_latest(lab_db):
    gid = seed(lab_db)
    add_odds(lab_db, "4202402X", AS_OF_NAIVE - timedelta(days=5), -120, 100)    # opening
    add_odds(lab_db, "4202402X", AS_OF_NAIVE - timedelta(days=1), -200, 170)    # moved line, still before as_of
    row, prov = build(lab_db, gid)
    assert row["opening_home_no_vig"] == pytest.approx(no_vig_home(-120, 100))
    assert prov["opening_home_no_vig"] == pd.Timestamp(AS_OF_NAIVE - timedelta(days=5), tz="UTC")


def test_a_snapshot_exactly_at_as_of_is_excluded_and_after_as_of_is_ignored(lab_db):
    gid = seed(lab_db)
    add_odds(lab_db, "4202402X", AS_OF_NAIVE, -300, 250)                         # fetched_at == as_of: strict
    add_odds(lab_db, "4202402X", AS_OF_NAIVE + timedelta(minutes=10), -400, 330)
    row, prov = build(lab_db, gid)
    assert pd.isna(row["opening_home_no_vig"]) and pd.isna(prov["opening_home_no_vig"])
    add_odds(lab_db, "4202402X", AS_OF_NAIVE - timedelta(seconds=1), -110, -110)  # one second earlier counts
    row, prov = build(lab_db, gid)
    assert row["opening_home_no_vig"] == pytest.approx(0.5)
    assert prov["opening_home_no_vig"] < pd.Timestamp(AS_OF_NAIVE, tz="UTC")


def test_provenance_is_the_chosen_fetched_at_made_timezone_aware(lab_db):
    gid = seed(lab_db)
    fetched = AS_OF_NAIVE - timedelta(hours=7, minutes=13)
    add_odds(lab_db, "4202402X", fetched, 140, -160)
    _, prov = build(lab_db, gid)
    assert prov["opening_home_no_vig"] == fetched.replace(tzinfo=timezone.utc)


def test_snapshots_without_a_usable_price_pair_are_skipped(lab_db):
    gid = seed(lab_db)
    add_odds(lab_db, "4202402X", AS_OF_NAIVE - timedelta(days=3), None, None)
    add_odds(lab_db, "4202402X", AS_OF_NAIVE - timedelta(days=2), -130, 110)
    row, _ = build(lab_db, gid)
    assert row["opening_home_no_vig"] == pytest.approx(no_vig_home(-130, 110))


def test_other_games_and_other_sports_never_leak_in(lab_db):
    gid = seed(lab_db)
    add_odds(lab_db, "9999999", AS_OF_NAIVE - timedelta(days=3), -500, 400)      # a different ESPN game
    row, _ = build(lab_db, gid)
    assert pd.isna(row["opening_home_no_vig"])


def test_game_without_an_espn_id_gets_nan(lab_db):
    add_game(lab_db, "2024_02_NO_ESPN", 2024, 2, "BBB", "AAA", espn=None)
    row, _ = build(lab_db, "2024_02_NO_ESPN")
    assert pd.isna(row["opening_home_no_vig"])


def test_market_feature_requires_include_market(lab_db):
    gid = seed(lab_db)
    lab_db.commit()
    with pytest.raises(ValueError):
        build_pregame_features(lab_db, game_ids=[gid], include_market=False, feature_keys=KEY)
    features, _ = build_pregame_features(lab_db, game_ids=[gid], include_market=False)  # default = performance
    assert "opening_home_no_vig" not in features.columns
    features, _ = build_pregame_features(lab_db, game_ids=[gid], include_market=True, feature_keys=["elo_diff"])
    assert "opening_home_no_vig" not in features.columns                          # only when requested/default
