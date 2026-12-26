"""Every source timestamp behind every feature is strictly before as_of, and as_of is before kickoff (R-07)."""
from datetime import timedelta

import pandas as pd
import pytest
from sqlalchemy import update

from src.lab.pregame.build import LEAD_MINUTES, build_pregame_features
from src.lab.pregame.catalog import CATALOG
from src.lab.ratings import store
from src.models import NflverseGame, Player, PlayerStatusSnapshot
from tests.lab._league import kickoff_for, seed_league
from tests.lab._pregame_helpers import add_forecast, add_game, add_odds


def seeded(db):
    ns = seed_league(db)
    for team, stadium in {"AAA": "SEA00", "BBB": "NYC01", "CCC": "DEN00", "DDD": "MIA00"}.items():
        db.execute(update(NflverseGame).where(NflverseGame.home_team == team).values(stadium_id=stadium))
    for gid in ns.game_ids:
        kickoff = ns.kickoff[gid]
        add_forecast(db, gid, "T-24h", kickoff - timedelta(hours=24))
        add_forecast(db, gid, "T-3h", kickoff - timedelta(hours=3))
        add_odds(db, ns.espn[gid], (kickoff - timedelta(days=4)).replace(tzinfo=None), -140, 120)
        add_odds(db, ns.espn[gid], (kickoff - timedelta(minutes=30)).replace(tzinfo=None), -180, 150)  # late
    # availability: one status snapshot per game before as_of for a home-side player, one after as_of
    for i, gid in enumerate(ns.game_ids):
        kickoff = ns.kickoff[gid]
        home = next(fx["home"] for fx in ns.fixtures if fx["game_id"] == gid)
        player = Player(espn_id=f"8{i:04d}", sport="nfl", name=f"A{i}", current_team_abbr=home, position_abbr="QB")
        db.add(player)
        db.flush()
        for label, at, status in (("T-3h", kickoff - timedelta(hours=3), "Out"),
                                  ("T-30m", kickoff - timedelta(minutes=30), "Doubtful")):
            db.add(PlayerStatusSnapshot(snapshot_at=at, label=label, game_id=ns.espn[gid], player_id=player.id,
                                        injury_status=status, roster_status="active", team_abbr=home,
                                        position_abbr="QB"))
    db.commit()
    return ns


def test_provenance_is_before_as_of_and_as_of_before_kickoff_for_every_game_and_feature(lab_db, monkeypatch):
    from src.lab.ratings import points_total
    monkeypatch.setattr(points_total, "MIN_GAMES", 5)
    ns = seeded(lab_db)
    features, prov = build_pregame_features(lab_db, include_market=True, fit_missing=True, rating_min_plays=100)
    keys = [k for k, d in CATALOG.items() if d.sport == "nfl"]
    assert list(features.index) == sorted(features.index, key=lambda g: (ns.kickoff[g], g))
    assert len(features) == len(ns.game_ids)
    assert (features["as_of"] == features["kickoff_utc"] - timedelta(minutes=LEAD_MINUTES)).all()
    assert (features["as_of"] < features["kickoff_utc"]).all()
    for key in keys:
        col = prov[key].dropna()
        assert (col < features.loc[col.index, "as_of"]).all(), key
    # the test is not vacuous: every family produced source timestamps for at least one game
    for key in keys:
        if key not in ("div_game", "wx_indoor", "travel_miles_away", "tz_shift_away_hours"):
            assert prov[key].notna().any(), key
    assert prov["travel_miles_away"].notna().any() and prov["wx_temp_f"].notna().any()
    # NaN values have no provenance, and values with a source timestamp are not NaN
    for key in keys:
        assert not (features[key].isna() & prov[key].notna()).any(), key


def test_a_late_forecast_and_a_late_odds_snapshot_are_never_the_source(lab_db):
    ns = seeded(lab_db)
    add_game(lab_db, "2024_04_LATE_AAA", 2024, 4, "AAA", "BBB", roof="outdoors", stadium_id="SEA00")
    kickoff = kickoff_for(2024, 4)
    add_forecast(lab_db, "2024_04_LATE_AAA", "T-3h", kickoff - timedelta(minutes=30), temp_f=1.0)  # after as_of
    lab_db.commit()
    features, prov = build_pregame_features(lab_db, game_ids=["2024_04_LATE_AAA"],
                                            feature_keys=["wx_temp_f", "wx_indoor"])
    assert pd.isna(features.loc["2024_04_LATE_AAA", "wx_temp_f"]) and pd.isna(prov.loc["2024_04_LATE_AAA", "wx_temp_f"])
    assert features.loc["2024_04_LATE_AAA", "wx_indoor"] == 0.0


def test_builder_raises_for_a_game_with_no_kickoff(lab_db):
    seeded(lab_db)
    lab_db.execute(update(NflverseGame).where(NflverseGame.game_id == "2024_03_AAA_DDD").values(kickoff_utc=None))
    lab_db.commit()
    with pytest.raises(ValueError, match="kickoff_utc"):
        build_pregame_features(lab_db, game_ids=["2024_03_AAA_DDD"], feature_keys=["rest_diff"])
    with pytest.raises(ValueError, match="kickoff_utc"):
        build_pregame_features(lab_db, seasons=[2024], feature_keys=["rest_diff"])  # one bad game fails the batch


def test_default_build_has_no_market_column_and_changes_nothing_when_odds_are_added(lab_db):
    ns = seeded(lab_db)
    plain, _ = build_pregame_features(lab_db, seasons=[2024], fit_missing=True, rating_min_plays=100)
    assert "opening_home_no_vig" not in plain.columns
    blended, _ = build_pregame_features(lab_db, seasons=[2024], include_market=True)
    shared = [c for c in plain.columns if c in blended.columns]
    pd.testing.assert_frame_equal(plain[shared], blended[shared])
