"""NBA takeaway sentences (src/nba_analytics/takeaways.py): exact UI-SPEC wording, pure functions."""
import re

import pytest

from src.nba_analytics import takeaways as t

FORBIDDEN = re.compile(r"expected|projected|should", re.IGNORECASE)


def test_ordinal_matches_frontend():
    cases = {1: "1st", 2: "2nd", 3: "3rd", 4: "4th", 8: "8th", 11: "11th", 12: "12th", 13: "13th",
             21: "21st", 22: "22nd", 92: "92nd", 101: "101st", 111: "111th", 113: "113th", 30: "30th"}
    for n, text in cases.items():
        assert t.ordinal(n) == text
    assert t.ordinal(113) == "113th" and t.ordinal(92) == "92nd"


def test_possessive_and_window_phrase():
    assert t.possessive("Celtics") == "Celtics'"
    assert t.possessive("Heat") == "Heat's"
    assert t.window_phrase(None) == ""
    assert t.window_phrase(5) == " over the last 5 games"
    assert t.window_phrase(1) == " over the last game"


def test_delta_and_percent_formatting():
    assert t.fmt_pct(0.612) == "61.2%"
    assert t.fmt_delta_pct(0.062) == "+6.2%"
    assert t.fmt_delta_pct(-0.011) == "-1.1%"
    assert t.fmt_delta_pct(0.0) == "0.0%"
    assert t.fmt_delta_pct(-0.0001) == "0.0%"
    assert t.fmt_delta_pts(3.14) == "+3.1" and t.fmt_delta_pts(-3.14, signed=False) == "3.1"
    assert t.fmt_pct(None) is None and t.fmt_delta_pct(None) is None


@pytest.mark.parametrize("p,expected", [
    (99, "Top 1% of guards in true shooting."),
    (95, "Top 5% of guards in true shooting."),
    (90, "Top 10% of guards in true shooting."),
    (89, "Above the guard average in true shooting (89th percentile)."),
    (75, "Above the guard average in true shooting (75th percentile)."),
    (62, "Above the guard average in true shooting (62nd percentile)."),
    (60, "Above the guard average in true shooting (60th percentile)."),
    (59, "Near the guard average in true shooting."),
    (50, "Near the guard average in true shooting."),
    (40, "Near the guard average in true shooting."),
    (39, "Below the guard average in true shooting (39th percentile)."),
    (21, "Below the guard average in true shooting (21st percentile)."),
    (11, "Below the guard average in true shooting (11th percentile)."),
    (10, "Bottom 10% of guards in true shooting."),
    (3, "Bottom 3% of guards in true shooting."),
])
def test_t1_bands_and_boundaries(p, expected):
    assert t.t1(p, "guards", "guard", False, None) == expected


def test_t1_extremes_never_say_zero_percent():
    assert t.t1(100, "guards", "guard") == "Top 1% of guards in true shooting."
    assert t.t1(0, "guards", "guard") == "Bottom 1% of guards in true shooting."


def test_t1_descriptive_usage_variants():
    assert t.t1(70, "guards", "guard", True) == "Uses more possessions than 70% of guards."
    assert t.t1(50, "guards", "guard", True) == "Uses more possessions than 50% of guards."
    assert t.t1(30, "guards", "guard", True) == "Uses fewer possessions than 70% of guards."
    assert t.t1(30, "centers", "center", True, 10) == "Uses fewer possessions than 70% of centers over the last 10 games."


def test_t1_window_suffix():
    assert t.t1(95, "forwards", "forward", False, 5) == "Top 5% of forwards in true shooting over the last 5 games."
    assert t.t1(75, "forwards", "forward", False, 10) == (
        "Above the forward average in true shooting (75th percentile) over the last 10 games.")
    assert t.t1(50, "centers", "center", False, 1) == "Near the center average in true shooting over the last game."


def test_t1_none_in_none_out():
    assert t.t1(None, "guards", "guard") is None


def test_t3_up_down_in_line():
    assert t.t3(0.612, 0.570, 5) == "Last 5 games: 61.2% true shooting, up from 57.0% for the season."
    assert t.t3(0.520, 0.570, 10) == "Last 10 games: 52.0% true shooting, down from 57.0% for the season."
    assert t.t3(0.574, 0.570, 5) == "Last 5 games: 57.4% true shooting, in line with the season."


def test_t3_one_point_boundary():
    assert t.t3(0.5799, 0.570, 5).endswith("in line with the season.")     # 0.99 points
    assert "in line" not in t.t3(0.580, 0.570, 5)                          # 1.0 point
    assert "up from" in t.t3(0.580, 0.570, 5)
    assert "down from" in t.t3(0.560, 0.570, 5)


def test_t3_single_game_and_none():
    assert t.t3(0.650, 0.570, 1).startswith("Last game: 65.0% true shooting, up from")
    assert t.t3(None, 0.57, 5) is None and t.t3(0.5, None, 5) is None and t.t3(0.5, 0.5, None) is None


def test_t4_better_and_worse_offense():
    assert t.t4("Celtics", "team_off_rating", 8, 3.14, "better") == (
        "Celtics offense is 8th of 30 in offensive rating, +3.1 pts per 100 possessions better "
        "than the league average.")
    assert t.t4("Celtics", "team_off_rating", 22, -3.14, "worse") == (
        "Celtics offense is 22nd of 30 in offensive rating, 3.1 pts per 100 possessions worse "
        "than the league average.")


def test_t4_defense_wording_and_window():
    text = t.t4("Heat", "team_def_rating", 5, 2.4, "better", 5)
    assert text == ("Heat defense is 5th of 30 in defensive rating allowed, +2.4 pts per 100 possessions "
                    "better than the league average over the last 5 games.")
    assert "defense" in text and "allowed" in text
    pct = t.t4("Heat", "team_opp_efg_pct", 28, 0.012, "worse")
    assert pct == ("Heat defense is 28th of 30 in opponent effective field goal percentage allowed, "
                   "1.2% worse than the league average.")


def test_t4_other_kinds_and_pace():
    assert t.t4("Knicks", "team_net_rating", 3, 5.0, "better") == (
        "Knicks are 3rd of 30 in net rating, +5.0 pts per 100 possessions better than the league average.")
    assert t.t4("Knicks", "team_efg_pct", 11, 0.008, "better") == (
        "Knicks offense is 11th of 30 in effective field goal percentage, +0.8% better than the league average.")
    assert t.t4("Knicks", "pace", 3, 1.0, "better") is None
    assert t.t4(None, "team_off_rating", 3, 1.0, "better") is None
    with pytest.raises(ValueError):
        t.t4("Knicks", "team_off_rating", 3, 1.0, "higher")


def test_t5_all_four_corners():
    assert t.t5("Celtics", 8, 3) == "Celtics sit in the strong offense, strong defense corner: 8th on offense, 3rd on defense."
    assert t.t5("Celtics", 8, 24) == "Celtics sit in the strong offense, weak defense corner: 8th on offense, 24th on defense."
    assert t.t5("Celtics", 20, 11) == "Celtics sit in the strong defense, weak offense corner: 20th on offense, 11th on defense."
    assert t.t5("Celtics", 28, 22) == "Celtics sit in the weak offense, weak defense corner: 28th on offense, 22nd on defense."


def test_t5_half_boundary_and_override():
    assert "strong offense, strong defense" in t.t5("Suns", 15, 15)
    assert "weak offense, weak defense" in t.t5("Suns", 16, 16)
    assert "weak offense, weak defense" in t.t5("Suns", 8, 8, off_strong=False, def_strong=False)
    assert t.t5("Suns", None, 8) is None


def test_ts1_player_and_team():
    assert t.ts1("Above the Break 3", 0.381, 0.062) == "Best shooting zone: Above the Break 3, 38.1% (+6.2% vs league)."
    assert t.ts1("Mid-Range", 0.40, -0.012) == "Best shooting zone: Mid-Range, 40.0% (-1.2% vs league)."
    assert t.ts1("Above the Break 3", 0.369, 0.014, name="Celtics", team=True) == (
        "Celtics shoot 36.9% from above the break, +1.4% vs league.")
    assert t.ts1("Restricted Area", 0.66, 0.02, name="Celtics", team=True) == (
        "Celtics shoot 66.0% from the restricted area, +2.0% vs league.")
    assert t.ts1("Mid-Range", None, 0.0) is None
    assert t.ts1("Mid-Range", 0.4, 0.0, team=True) is None  # a team sentence needs the name


def test_pick_best_zone_player_rule():
    zones = [
        {"zone": "Left Corner 3", "fga": 5, "pct": 0.80, "delta": 0.40},     # huge delta, tiny sample
        {"zone": "Mid-Range", "fga": 40, "pct": 0.45, "delta": 0.04},
        {"zone": "Above the Break 3", "fga": 120, "pct": 0.38, "delta": 0.06},
    ]
    assert t.pick_best_zone(zones)["zone"] == "Above the Break 3"
    small = [{"zone": "A", "fga": 3, "pct": 0.5, "delta": 0.1}, {"zone": "B", "fga": 9, "pct": 0.3, "delta": -0.1}]
    assert t.pick_best_zone(small)["zone"] == "B"  # nobody has 20, so most attempts wins
    assert t.pick_best_zone([]) is None


def test_pick_best_zone_team_rule_is_attempts_weighted():
    zones = [
        {"zone": "Corner", "fga": 50, "pct": 0.5, "delta": 0.10},             # 5.0
        {"zone": "Above the Break 3", "fga": 600, "pct": 0.37, "delta": 0.014},  # 8.4
    ]
    assert t.pick_best_zone(zones, team=True)["zone"] == "Above the Break 3"


def test_pick_takeaway_metric_uses_largest_directional_gap():
    rows = [
        {"key": "pace", "direction": "descriptive", "z": 3.0},
        {"key": "team_efg_pct", "direction": "higher_better", "z": 0.4},
        {"key": "team_def_rating", "direction": "lower_better", "z": -1.2},
        {"key": "team_tov_rate", "direction": "lower_better", "z": None, "value": None},
    ]
    assert t.pick_takeaway_metric(rows)["key"] == "team_def_rating"
    from_dist = [{"key": "a", "direction": "higher_better", "value": 112.0,
                  "league_distribution": {"mean": 110.0, "sd": 2.0}},
                 {"key": "b", "direction": "higher_better", "value": 0.55,
                  "league_distribution": {"mean": 0.50, "sd": 0.01}}]
    assert t.pick_takeaway_metric(from_dist)["key"] == "b"
    assert t.pick_takeaway_metric([{"direction": "descriptive", "z": 1.0}]) is None
    assert t.pick_takeaway_metric([]) is None


def test_no_sentence_uses_forbidden_words():
    outputs = []
    for p in range(0, 101, 5):
        for window in (None, 1, 5, 10):
            outputs.append(t.t1(p, "guards", "guard", False, window))
            outputs.append(t.t1(p, "guards", "guard", True, window))
    for kind in t.TEAM_T4:
        for direction in ("better", "worse"):
            outputs.append(t.t4("Celtics", kind, 8, 1.5, direction, 5))
    for off, dfn in ((1, 1), (1, 30), (30, 1), (30, 30)):
        outputs.append(t.t5("Celtics", off, dfn))
    outputs += [t.t3(0.6, 0.5, 5), t.t3(0.5, 0.6, 1), t.t3(0.5, 0.5, 5)]
    for zone in t.ZONE_PHRASES:
        outputs.append(t.ts1(zone, 0.4, 0.01))
        outputs.append(t.ts1(zone, 0.4, 0.01, name="Celtics", team=True))
    assert len(outputs) > 50
    for text in outputs:
        assert text and not FORBIDDEN.search(text), text
