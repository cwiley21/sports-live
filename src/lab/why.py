"""The plain-words "why" line of a game: the two strongest inputs behind a probability (plan 17-06).

Learner notes
-------------
* A logistic model's log-odds are a sum of terms, one per input: coefficient * (scaled value). The two terms with
  the largest absolute size are the "two strongest inputs". Their sign says which side they favour.
* The matchup model already stores its drivers in points (pass matchup, rush matchup, home field), so its
  "why" only groups and ranks those.
* The output is for the public page: short phrases from a fixed label map, never a coefficient, a fit number
  or a raw feature name (T-17-23). The only digits ever shown are the Elo-style edge, which reads naturally.
* Pure functions, no database.
"""
from __future__ import annotations

import math
from typing import Iterable, Mapping, Optional, Sequence

SEPARATOR = " · "
TOP_N = 2
_EPS = 1e-9

# feature key -> phrase template. {team} is the favoured side's abbreviation; {n} is the rounded size of the
# input, used only where a number reads naturally (an Elo difference).
SHORT_LABEL: dict[str, str] = {
    # NFL logistic inputs
    "elo_diff": "{team} Elo edge +{n}",
    "matchup_margin_pred": "{team} stronger rating-adjusted matchup",
    "rest_diff": "{team} more rested",
    "div_game": "Divisional game favours {team}",
    "roll_off_epa_l5_diff": "{team} stronger recent offense",
    "roll_def_epa_l5_diff": "{team} stronger recent defense",
    # NFL forecast-weather inputs (the weather variant)
    "wx_temp_f": "Temperature favours {team}",
    "wx_wind_mph": "Wind favours {team}",
    "wx_precip_prob": "Precipitation favours {team}",
    "wx_indoor": "Indoor setting favours {team}",
    # NBA logistic inputs
    "nba_elo_diff": "{team} Elo edge +{n}",
    "nba_net_rtg_season_diff": "{team} stronger season net rating",
    "nba_net_rtg_l10_diff": "{team} stronger recent net rating",
    "nba_rest_diff": "{team} more rested",
    "nba_b2b_home": "Back-to-back affects {team}",
    "nba_b2b_away": "Back-to-back affects {team}",
}
# keys whose phrase shows a number: the size is the raw input, not the contribution
_NUMERIC = frozenset({"elo_diff", "nba_elo_diff"})
# a back-to-back flag hurts the side that is playing one: the phrase names the other side's advantage instead
_NAMES_OTHER_SIDE = frozenset({"nba_b2b_home", "nba_b2b_away"})
# yes/no inputs are only worth a sentence when the flag is set ("divisional game" for a non-divisional game is noise)
_FLAGS = frozenset({"div_game", "wx_indoor", "nba_b2b_home", "nba_b2b_away"})

_GROUP_LABEL = {
    "pass": "{team} pass matchup edge",
    "rush": "{team} rush matchup edge",
    "field": "{team} home-field edge",
}


def _finite(value) -> Optional[float]:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _term(fit_json: Mapping, values: Mapping, index: int, name: str) -> Optional[float]:
    """coefficient * scaled value for one input, or None when the input is missing (it is then left out)."""
    x = _finite(values.get(name))
    if x is None:
        return None
    coef = _finite(fit_json["coefficients"][index])
    mean = _finite(fit_json["scaler_mean"][index]) or 0.0
    scale = _finite(fit_json["scaler_scale"][index]) or 1.0
    if coef is None:
        return None
    return coef * (x - mean) / scale


def logit_why(fit_json: Optional[Mapping], values: Mapping, home_abbr: str, away_abbr: str,
              labels: Optional[Mapping[str, str]] = None) -> list[str]:
    """Up to two plain-words reasons, strongest absolute contribution first.

    A contribution is `coefficient * (x - scaler_mean) / scaler_scale`; a positive one favours the home side.
    Inputs with no value, no label or no effect are dropped, so the list may be shorter than two (or empty).
    """
    if not fit_json:
        return []
    labels = SHORT_LABEL if labels is None else labels
    scored = []
    try:
        names = list(fit_json["features"])
        for i, name in enumerate(names):
            if name not in labels:
                continue
            if name in _FLAGS and (_finite(values.get(name)) or 0.0) < 0.5:
                continue
            c = _term(fit_json, values, i, name)
            if c is None or abs(c) < _EPS:
                continue
            scored.append((abs(c), name, c))
    except (KeyError, IndexError, TypeError):
        return []
    scored.sort(key=lambda t: (-t[0], t[1]))
    out: list[str] = []
    for _mag, name, c in scored[:TOP_N]:
        favoured_home = c > 0
        if name in _NAMES_OTHER_SIDE:
            favoured_home = not favoured_home
        team = home_abbr if favoured_home else away_abbr
        n = ""
        if name in _NUMERIC:
            n = str(int(round(abs(_finite(values.get(name)) or 0.0))))
        out.append(labels[name].format(team=team, n=n))
    return out


def _group(key: str) -> Optional[str]:
    if "pass" in key:
        return "pass"
    if "rush" in key:
        return "rush"
    if "home_field" in key:
        return "field"
    return None


def matchup_why(contributions: Optional[Iterable | Mapping], home_abbr: str, away_abbr: str) -> list[str]:
    """Up to two plain-words reasons from the matchup model's point contributions.

    `contributions` is the stored list of {"key", "points"} terms (or a {key: points} mapping). Terms are grouped
    into pass matchup, rush matchup and home field; a group's sign says which side it favours.
    """
    if not contributions:
        return []
    items: Sequence = list(contributions.items()) if isinstance(contributions, Mapping) else [
        (t.get("key"), t.get("points")) for t in contributions if isinstance(t, Mapping)]
    totals: dict[str, float] = {}
    for key, pts in items:
        g, v = _group(str(key)), _finite(pts)
        if g is not None and v is not None:
            totals[g] = totals.get(g, 0.0) + v
    ranked = sorted(((abs(v), g, v) for g, v in totals.items() if abs(v) >= _EPS), key=lambda t: (-t[0], t[1]))
    return [_GROUP_LABEL[g].format(team=home_abbr if v > 0 else away_abbr) for _m, g, v in ranked[:TOP_N]]


def join_why(parts: Optional[Sequence[str]]) -> Optional[str]:
    """The parts joined with a middle dot; None when there is nothing to say (the page shows its own fallback)."""
    usable = [p for p in (parts or []) if p]
    return SEPARATOR.join(usable) if usable else None
