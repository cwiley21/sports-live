"""Feature snapshots are stored idempotently and read back exactly (D-03, T-15-32)."""
from datetime import datetime, timezone

import pandas as pd
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from src.lab.pregame.build import build_pregame_features
from src.lab.pregame.catalog import CATALOG
from src.lab.pregame.persist import load_features, persist_features
from src.models import PregameFeatureValue
from tests.lab._league import seed_league

BUILT_AT = datetime(2024, 9, 1, tzinfo=timezone.utc)


def built(db, **kwargs):
    ns = seed_league(db)
    features, _ = build_pregame_features(db, seasons=[2024], fit_missing=True, rating_min_plays=100, **kwargs)
    return ns, features


def count(db):
    db.rollback()
    return db.scalar(select(func.count()).select_from(PregameFeatureValue))


def test_persist_writes_one_row_per_game_and_feature_and_is_idempotent(lab_db):
    ns, features = built(lab_db)
    keys = [c for c in features.columns if c in CATALOG]
    first = persist_features(lab_db, features, built_at=BUILT_AT)
    assert first == len(features) * len(keys) == count(lab_db)
    assert persist_features(lab_db, features, built_at=BUILT_AT) == 0
    assert count(lab_db) == first


def test_stored_values_equal_the_built_frame_and_nan_is_null(lab_db):
    ns, features = built(lab_db)
    persist_features(lab_db, features, built_at=BUILT_AT)
    keys = [c for c in features.columns if c in CATALOG]
    assert features[keys].isna().any().any()  # the seed league has NaNs (no weather, unknown venues)
    nulls = lab_db.scalar(select(func.count()).select_from(PregameFeatureValue).where(PregameFeatureValue.value.is_(None)))
    assert nulls == int(features[keys].isna().sum().sum())
    stored = load_features(lab_db, features.index)
    pd.testing.assert_frame_equal(stored[keys].sort_index(), features[keys].sort_index(),
                                  check_dtype=False, check_names=False)
    assert (stored["as_of"].sort_index() == features["as_of"].sort_index()).all()


def test_a_different_as_of_is_a_separate_snapshot_and_nothing_is_rewritten(lab_db):
    ns, features = built(lab_db)
    n1 = persist_features(lab_db, features, built_at=BUILT_AT)
    earlier, _ = build_pregame_features(lab_db, seasons=[2024], lead_minutes=30,
                                        feature_keys=["elo_diff", "rest_diff"])
    n2 = persist_features(lab_db, earlier, built_at=BUILT_AT)
    assert n2 == len(earlier) * 2 and count(lab_db) == n1 + n2
    # load_features(as_of=...) returns exactly that snapshot
    one = earlier["as_of"].iloc[0].to_pydatetime()
    stored = load_features(lab_db, [earlier.index[0]], as_of=one)
    assert stored["elo_diff"].iloc[0] == pytest.approx(earlier["elo_diff"].iloc[0])


def test_a_stored_snapshot_is_never_overwritten_by_a_later_write(lab_db):
    # pregame_feature_values has a unique key (game_id, side, feature_key, as_of); ON CONFLICT DO NOTHING keeps
    # the first value, so a rebuild that produced a different number cannot rewrite history (T-15-32)
    ns, features = built(lab_db)
    persist_features(lab_db, features, built_at=BUILT_AT)
    changed = features.copy()
    changed["elo_diff"] = changed["elo_diff"] + 1000.0
    assert persist_features(lab_db, changed, built_at=BUILT_AT) == 0
    stored = load_features(lab_db, features.index)
    pd.testing.assert_series_equal(stored["elo_diff"].sort_index(), features["elo_diff"].sort_index(),
                                   check_names=False)


@pytest.mark.parametrize("lead", [-1, 61, 90])
def test_a_lead_beyond_the_training_bound_is_refused(lab_db, lead):
    """WR-04: weekly fits are bounded for a lead of at most 60 minutes, so a longer lead is not supported."""
    built(lab_db)
    with pytest.raises(ValueError, match="lead_minutes must be in"):
        build_pregame_features(lab_db, seasons=[2024], lead_minutes=lead, feature_keys=["elo_diff"])
    build_pregame_features(lab_db, seasons=[2024], lead_minutes=60, feature_keys=["elo_diff"])  # the limit itself
