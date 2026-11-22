"""Elo ratings built only from stored results, with the as-of (no leakage) guarantee.

Learner note (Elo). Every team has a number. Before a game the expected home win probability is
    p_home = 1 / (1 + 10 ** (-(home - away + HOME_ADVANTAGE) / 400))
After the game both ratings move toward the result: more for an upset, more for a bigger margin.
The rating a model may use for game G is the one recorded BEFORE G was applied, which is exactly the
leakage rule (R-07): nothing about G's own score can reach G's pre-game rating.

Why the ordering matters. `compute_elo` records each game's PRE-game ratings first and only then
applies that game's result, and the caller must hand games in a fixed chronological order
(season, week, gameday, kickoff_utc with nulls last, game_id). Sorting plus record-then-update is the
entire leakage defence; tests/lab/test_elo_asof.py proves it by changing one score and showing that
game's own pre-game numbers do not move.

The constants below are the standard untuned starting values used by public NFL Elo models. They are
NOT fitted to this data, and a later plan may tune them only inside a walk-forward fold.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable, Optional

ELO_INIT = 1500.0       # rating of a team the first time it appears
ELO_K = 20.0            # how far one game can move a rating before the margin multiplier
ELO_HFA = 48.0          # home-field advantage, in rating points
SEASON_CARRY = 0.67     # new-season rating = 0.67 * old + 0.33 * 1500 (regression to the mean)
MOV_SCALE = 2.2         # margin multiplier: ln(|margin|+1) * 2.2 / (0.001 * winner_gap + 2.2)
MOV_DIFF_WEIGHT = 0.001


@dataclass(frozen=True)
class EloPre:
    """Ratings of both teams BEFORE the game, and the home win probability they imply."""
    home_pre: float
    away_pre: float
    p_home: float


def elo_diff(pre: EloPre) -> float:
    """Home pre-game rating minus away pre-game rating (home-field term not included)."""
    return pre.home_pre - pre.away_pre


def expected_home(home_rating: float, away_rating: float, hfa: float = ELO_HFA) -> float:
    return 1.0 / (1.0 + 10.0 ** (-(home_rating - away_rating + hfa) / 400.0))


def _get(game: Any, name: str) -> Any:
    if isinstance(game, dict):
        return game.get(name)
    return getattr(game, name, None)


def compute_elo(games: Iterable[Any], *, k: float = ELO_K, hfa: float = ELO_HFA,
                season_carry: float = SEASON_CARRY) -> dict[str, EloPre]:
    """Return {game_id: EloPre} for every game, from games in chronological order.

    Each item needs game_id, season, home_team, away_team, home_score, away_score (dict or object).
    A game with a null score gets pre-game ratings but causes no update (it is unplayed, or the
    result is not stored yet). The season carry is applied whenever `season` changes.

    `k`, `hfa` and `season_carry` default to the NFL constants, so a call without keywords is unchanged;
    the NBA adapter (src/lab/nba/features.py) passes its own values.
    """
    ratings: dict[str, float] = {}
    out: dict[str, EloPre] = {}
    current_season: Optional[int] = None

    for g in games:
        season = _get(g, "season")
        if current_season is None:
            current_season = season
        elif season != current_season:
            if season < current_season:
                raise ValueError("games must be sorted by season ascending (as-of rule)")
            for team in ratings:
                ratings[team] = season_carry * ratings[team] + (1.0 - season_carry) * ELO_INIT
            current_season = season

        home, away = _get(g, "home_team"), _get(g, "away_team")
        if home is None or away is None:
            continue
        r_home = ratings.setdefault(home, ELO_INIT)
        r_away = ratings.setdefault(away, ELO_INIT)

        # 1. record the PRE-game state (this is all a model is ever allowed to see) ...
        p_home = expected_home(r_home, r_away, hfa)
        out[_get(g, "game_id")] = EloPre(home_pre=r_home, away_pre=r_away, p_home=p_home)

        # 2. ... and only then apply this game's result.
        hs, as_ = _get(g, "home_score"), _get(g, "away_score")
        if hs is None or as_ is None:
            continue
        margin = hs - as_
        result = 1.0 if margin > 0 else (0.0 if margin < 0 else 0.5)
        # rating gap of the winner over the loser, home-field included (home perspective on a tie)
        home_gap = r_home - r_away + hfa
        winner_gap = -home_gap if margin < 0 else home_gap
        # a tie still pulls the two ratings together, so its margin counts as 1 rather than 0
        mov = math.log(max(abs(margin), 1) + 1.0) * MOV_SCALE / (MOV_DIFF_WEIGHT * winner_gap + MOV_SCALE)
        shift = k * mov * (result - p_home)
        ratings[home] = r_home + shift
        ratings[away] = r_away - shift  # zero-sum: what one team gains the other loses
    return out


def load_elo_games(db) -> list[dict]:
    """All stored games (1999 onward, REG and POST) as plain dicts in chronological order.

    Returns plain dicts, not ORM rows, so the caller can end its transaction (the 60 s
    idle-in-transaction rule) and then run `compute_elo` on pure Python data.
    """
    from sqlalchemy import select

    from src.models import NflverseGame as G

    stmt = (
        select(G.game_id, G.season, G.week, G.home_team, G.away_team, G.home_score, G.away_score)
        .where(G.season_type.in_(("REG", "POST")))
        .order_by(G.season, G.week, G.gameday, G.kickoff_utc.asc().nulls_last(), G.game_id)
    )
    return [dict(row._mapping) for row in db.execute(stmt)]
