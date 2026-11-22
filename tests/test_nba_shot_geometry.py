"""Shot coordinate convention gate for the court component (plan 16), proven on real payloads.

Why this exists: the court drawing assumes LOC_X / LOC_Y are in TENTHS OF FEET with the basket at
(0, 0), x across the court (negative = left) and y toward half court (positive). If a captured
shot disagrees with its own SHOT_DISTANCE, that assumption is wrong and plan 16 must not be built
until the convention is resolved. This test is the proof.

Learner note: SHOT_DISTANCE is in whole feet. hypot(x, y) / 10 is the straight-line distance from
the basket if the units are tenths of feet, so the two numbers must agree to about a foot.
"""
import math

import pytest

from tests._nba_captured import result_set

FILES = ["shotchart_team.json", "shotchart_player.json"]
PLAN_16_BLOCK = ("plan 16 (court component) must not be built until the shot coordinate "
                 "convention (tenths of feet, basket at the origin) is resolved")
CORNER_THREE_MIN_X_FT = 22.0   # corner three line is 22 ft from the basket centre line
RESTRICTED_AREA_MAX_FT = 4.0   # restricted-area arc is 4 ft from the basket
MIN_LOC_Y = -60                # basket is 5.25 ft (52.5 tenths) from the baseline; a little margin


def _shots(filename):
    rows = result_set(filename, "Shot_Chart_Detail")
    assert rows, "captured shot chart is empty"
    return rows


def _dist_ft(row):
    return math.hypot(row["LOC_X"], row["LOC_Y"]) / 10


@pytest.mark.parametrize("filename", FILES)
def test_distance_matches_coordinates_for_99_percent_of_shots(filename):
    rows = _shots(filename)
    off = [r for r in rows if abs(_dist_ft(r) - r["SHOT_DISTANCE"]) > 1.0]
    share_ok = 1 - len(off) / len(rows)
    assert share_ok >= 0.99, (
        f"{len(off)} of {len(rows)} shots disagree with SHOT_DISTANCE by more than 1.0 ft; {PLAN_16_BLOCK}")


@pytest.mark.parametrize("filename", FILES)
def test_restricted_area_shots_are_within_4_ft_of_the_basket(filename):
    zone = [r for r in _shots(filename) if r["SHOT_ZONE_BASIC"] == "Restricted Area"]
    assert zone, "no Restricted Area shots captured, so the convention cannot be checked"
    far = [r for r in zone if _dist_ft(r) > RESTRICTED_AREA_MAX_FT]
    assert not far, f"{len(far)} Restricted Area shots are over 4 ft out; {PLAN_16_BLOCK}"


@pytest.mark.parametrize("filename", FILES)
def test_corner_threes_are_at_least_22_ft_wide(filename):
    corner = [r for r in _shots(filename) if r["SHOT_ZONE_BASIC"] in ("Left Corner 3", "Right Corner 3")]
    assert corner, "no corner-three shots captured, so the convention cannot be checked"
    narrow = [r for r in corner if abs(r["LOC_X"]) / 10 < CORNER_THREE_MIN_X_FT]
    assert not narrow, f"{len(narrow)} corner threes are under 22 ft wide; {PLAN_16_BLOCK}"


@pytest.mark.parametrize("filename", FILES)
def test_corner_side_matches_the_sign_of_x(filename):
    for r in _shots(filename):
        if r["SHOT_ZONE_BASIC"] == "Left Corner 3":
            assert r["LOC_X"] < 0, PLAN_16_BLOCK
        elif r["SHOT_ZONE_BASIC"] == "Right Corner 3":
            assert r["LOC_X"] > 0, PLAN_16_BLOCK


@pytest.mark.parametrize("filename", FILES)
def test_y_points_toward_half_court_with_the_basket_at_the_origin(filename):
    rows = _shots(filename)
    assert min(r["LOC_Y"] for r in rows) >= MIN_LOC_Y, f"shots far behind the basket; {PLAN_16_BLOCK}"
    above_break = [r for r in rows if r["SHOT_ZONE_BASIC"] == "Above the Break 3"]
    assert above_break and all(r["LOC_Y"] > 0 for r in above_break), PLAN_16_BLOCK
    assert sum(r["LOC_Y"] > 0 for r in rows) / len(rows) > 0.8
