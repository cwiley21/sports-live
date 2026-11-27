"""The plain-words why line: strongest two inputs, no coefficient or feature-name leakage (T-17-23)."""
import re

import pytest

from src.lab import why
from src.lab.defaults import DEFAULT_MODELS, _LOGIT_FEATURES

BANNED = ("coef", "intercept", "log-odds", "bet", "lock", "value play")


def _fit(features, coefs, means=None, scales=None):
    n = len(features)
    return {"features": list(features), "coefficients": list(coefs),
            "scaler_mean": list(means or [0.0] * n), "scaler_scale": list(scales or [1.0] * n),
            "imputer_medians": [0.0] * n, "intercept": 0.3}


def _logit_fit():
    f = list(_LOGIT_FEATURES)
    return _fit(f, [0.9, 0.2, 0.1, 0.05, 0.4, -0.3])


VALUES = {"elo_diff": 45.2, "matchup_margin_pred": 1.0, "rest_diff": 1.0, "div_game": 0.0,
          "roll_off_epa_l5_diff": 0.8, "roll_def_epa_l5_diff": 0.5}


def test_every_pipeline_feature_has_a_short_label():
    for model in DEFAULT_MODELS.values():
        if model.kind == "pipeline":
            for key in model.feature_keys:
                assert key in why.SHORT_LABEL, f"{model.key}: feature {key} has no SHORT_LABEL entry"


def test_logit_why_returns_the_two_strongest_inputs_in_order():
    parts = why.logit_why(_logit_fit(), VALUES, "KC", "BUF")
    assert parts == ["KC Elo edge +45", "KC stronger recent offense"]


def test_direction_names_the_favoured_side():
    parts = why.logit_why(_logit_fit(), {**VALUES, "elo_diff": -60.0}, "KC", "BUF")
    assert parts[0] == "BUF Elo edge +60"
    # the defense term has a negative coefficient: a positive diff favours the away side
    parts = why.logit_why(_logit_fit(), {k: 0.0 for k in VALUES} | {"roll_def_epa_l5_diff": 1.0}, "KC", "BUF")
    assert parts == ["BUF stronger recent defense"]


def test_missing_inputs_are_dropped():
    values = {**VALUES, "elo_diff": None, "roll_off_epa_l5_diff": float("nan")}
    parts = why.logit_why(_logit_fit(), values, "KC", "BUF")
    assert all("Elo" not in p and "offense" not in p for p in parts)
    assert len(parts) == 2
    assert why.logit_why(_logit_fit(), {}, "KC", "BUF") == []


def test_unset_flags_are_not_reported():
    f = _fit(["div_game", "rest_diff"], [2.0, 0.1])
    assert why.logit_why(f, {"div_game": 0.0, "rest_diff": 1.0}, "KC", "BUF") == ["KC more rested"]
    assert why.logit_why(f, {"div_game": 1.0, "rest_diff": 1.0}, "KC", "BUF")[0] == "Divisional game favours KC"


def test_output_never_leaks_numbers_or_names():
    fit = _logit_fit()
    parts = why.logit_why(fit, VALUES, "KC", "BUF") + why.logit_why(fit, {**VALUES, "rest_diff": 5.0}, "KC", "BUF")
    for text in parts:
        low = text.lower()
        assert not any(b in low for b in BANNED), text
        assert not any(name in text for name in fit["features"]), text
        for c in fit["coefficients"] + [fit["intercept"]]:
            assert str(c) not in text
        digits = re.findall(r"\d+", text)
        assert digits == [] or "Elo edge" in text, text   # only the Elo figure carries a number


def test_labels_carry_no_betting_words():
    for phrase in why.SHORT_LABEL.values():
        assert not any(b in phrase.lower() for b in ("bet", "lock", "value play", "wager", "odds"))


def test_matchup_why_groups_and_ranks():
    terms = [{"key": "home_pass_off_vs_away_pass_def", "points": 2.0},
             {"key": "away_pass_off_vs_home_pass_def", "points": -0.5},
             {"key": "home_rush_off_vs_away_rush_def", "points": -0.2},
             {"key": "away_rush_off_vs_home_rush_def", "points": -0.4},
             {"key": "home_field", "points": 1.1}]
    assert why.matchup_why(terms, "KC", "BUF") == ["KC pass matchup edge", "KC home-field edge"]
    flipped = [{"key": "home_pass_off_vs_away_pass_def", "points": -3.0}, {"key": "home_field", "points": 1.0}]
    assert why.matchup_why(flipped, "KC", "BUF") == ["BUF pass matchup edge", "KC home-field edge"]
    assert why.matchup_why([], "KC", "BUF") == [] and why.matchup_why(None, "KC", "BUF") == []
    for text in why.matchup_why(terms, "KC", "BUF"):
        assert not re.search(r"\d", text) and "points" not in text


def test_join_why():
    assert why.join_why(["a", "b"]) == "a · b"
    assert why.join_why(["a"]) == "a"
    assert why.join_why([]) is None and why.join_why(None) is None


def test_malformed_fit_is_empty_not_an_error():
    assert why.logit_why({"features": ["elo_diff"]}, {"elo_diff": 3.0}, "KC", "BUF") == []
    assert why.logit_why(None, VALUES, "KC", "BUF") == []
