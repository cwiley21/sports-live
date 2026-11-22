"""Elo as-of property: the rating used for game G is built only from games before G."""
import math

import pytest

from src.lab.baselines import elo as elo_mod
from src.lab.baselines.elo import (
    ELO_HFA, ELO_INIT, ELO_K, MOV_DIFF_WEIGHT, MOV_SCALE, SEASON_CARRY,
    compute_elo, elo_diff, expected_home, load_elo_games,
)


def _g(gid, season, home, away, hs, as_):
    return {"game_id": gid, "season": season, "home_team": home, "away_team": away,
            "home_score": hs, "away_score": as_}


def _mov(margin, winner_gap):
    return math.log(abs(margin) + 1.0) * MOV_SCALE / (MOV_DIFF_WEIGHT * winner_gap + MOV_SCALE)


def test_first_game_of_every_team_starts_at_1500_with_home_edge():
    out = compute_elo([_g("g1", 2023, "AAA", "BBB", 24, 17), _g("g2", 2023, "CCC", "DDD", 10, 13)])
    for gid in ("g1", "g2"):
        pre = out[gid]
        assert pre.home_pre == ELO_INIT and pre.away_pre == ELO_INIT
        assert pre.p_home == pytest.approx(1 / (1 + 10 ** (-ELO_HFA / 400)))
        assert 0.5 < pre.p_home < 0.6  # equal teams, so only home-field pushes it above one half
        assert elo_diff(pre) == 0.0


def test_winner_gains_and_loser_loses_the_same_amount():
    games = [_g("g1", 2023, "AAA", "BBB", 27, 17), _g("g2", 2023, "AAA", "BBB", 20, 10)]
    out = compute_elo(games)
    first, second = out["g1"], out["g2"]
    assert second.home_pre > first.home_pre and second.away_pre < first.away_pre
    assert second.home_pre + second.away_pre == pytest.approx(2 * ELO_INIT)  # zero-sum
    p0 = expected_home(ELO_INIT, ELO_INIT)
    expected_shift = ELO_K * _mov(10, ELO_HFA) * (1 - p0)
    assert second.home_pre - ELO_INIT == pytest.approx(expected_shift)


def test_bigger_margin_and_bigger_upset_move_ratings_more():
    def shift(margin):
        out = compute_elo([_g("a", 2023, "AAA", "BBB", 20 + margin, 20), _g("b", 2023, "AAA", "BBB", 0, 0)])
        return out["b"].home_pre - ELO_INIT
    assert shift(21) > shift(3) > 0

    # an upset (weak home team beats a strong visitor) moves more than the favourite winning
    strong = [_g("w", 2023, "AAA", "CCC", 30, 10), _g("x", 2023, "AAA", "DDD", 30, 10)]
    base = compute_elo(strong + [_g("fav", 2023, "AAA", "BBB", 24, 17), _g("end", 2023, "AAA", "BBB", 0, 0)])
    upset = compute_elo(strong + [_g("fav", 2023, "BBB", "AAA", 24, 17), _g("end", 2023, "BBB", "AAA", 0, 0)])
    fav_gain = base["end"].home_pre - base["fav"].home_pre
    upset_gain = upset["end"].home_pre - upset["fav"].home_pre
    assert upset_gain > fav_gain > 0


def test_tie_pulls_ratings_together_and_stays_zero_sum():
    out = compute_elo([
        _g("a", 2023, "AAA", "CCC", 30, 10), _g("t", 2023, "AAA", "BBB", 17, 17),
        _g("n", 2023, "AAA", "BBB", 0, 0),
    ])
    # AAA was above 1500 and BBB at 1500; the home-field edge makes a tie a mild loss for the home side
    assert out["n"].home_pre + out["n"].away_pre == pytest.approx(out["t"].home_pre + out["t"].away_pre)
    assert out["n"].home_pre < out["t"].home_pre


def test_null_score_games_get_pre_ratings_but_change_nothing():
    out = compute_elo([
        _g("g1", 2023, "AAA", "BBB", None, None),
        _g("g2", 2023, "AAA", "BBB", None, None),
        _g("g3", 2023, "AAA", "CCC", 21, 20),
    ])
    assert out["g1"].home_pre == ELO_INIT and out["g2"].home_pre == ELO_INIT
    assert out["g2"].away_pre == ELO_INIT
    assert "g1" in out and "g2" in out
    assert out["g3"].home_pre == ELO_INIT  # nothing moved


def test_season_carry_shrinks_toward_1500():
    games = [_g("g1", 2023, "AAA", "BBB", 35, 10), _g("g2", 2024, "AAA", "BBB", 0, 0)]
    out = compute_elo(games)
    p0 = expected_home(ELO_INIT, ELO_INIT)
    end_2023_home = ELO_INIT + ELO_K * _mov(25, ELO_HFA) * (1 - p0)
    end_2023_away = 2 * ELO_INIT - end_2023_home
    assert out["g2"].home_pre == pytest.approx(SEASON_CARRY * end_2023_home + (1 - SEASON_CARRY) * ELO_INIT)
    assert out["g2"].away_pre == pytest.approx(SEASON_CARRY * end_2023_away + (1 - SEASON_CARRY) * ELO_INIT)
    assert ELO_INIT < out["g2"].home_pre < end_2023_home
    assert end_2023_away < out["g2"].away_pre < ELO_INIT


def test_season_order_violation_raises():
    with pytest.raises(ValueError):
        compute_elo([_g("a", 2024, "AAA", "BBB", 1, 0), _g("b", 2023, "AAA", "BBB", 1, 0)])


def test_poisoning_a_score_cannot_change_that_games_pre_rating(lab_db):
    from tests.lab._league import seed_league

    ns = seed_league(lab_db)
    games = load_elo_games(lab_db)
    lab_db.rollback()  # end the read transaction before the pure compute (X-1 rule)
    # chronological by (season, week); the unplayed 2024 week 3 comes last
    keys = [(g["season"], g["week"]) for g in games]
    assert keys == sorted(keys)
    assert {g["game_id"] for g in games} == set(ns.game_ids)
    assert games[-1]["game_id"] in ns.unplayed_ids

    base = compute_elo(games)
    target = ns.game_ids[2]  # a 2023 week 2 game: two earlier games, later games share its teams
    idx = next(i for i, g in enumerate(games) if g["game_id"] == target)

    poisoned = [dict(g) for g in games]
    poisoned[idx]["home_score"] = 0
    poisoned[idx]["away_score"] = 70
    changed = compute_elo(poisoned)

    # G's own pre-game numbers are untouched ...
    assert changed[target] == base[target]
    # ... every earlier game is untouched ...
    for g in games[:idx]:
        assert changed[g["game_id"]] == base[g["game_id"]]
    # ... and a later game that involves one of its teams does change
    involved = {games[idx]["home_team"], games[idx]["away_team"]}
    later = [g for g in games[idx + 1:] if involved & {g["home_team"], g["away_team"]}]
    assert later and any(changed[g["game_id"]] != base[g["game_id"]] for g in later)


def test_seeded_league_unplayed_game_gets_pre_ratings(lab_db):
    from tests.lab._league import seed_league

    ns = seed_league(lab_db)
    games = load_elo_games(lab_db)
    lab_db.rollback()
    out = compute_elo(games)
    assert set(out) == set(ns.game_ids)
    for gid in ns.unplayed_ids:
        pre = out[gid]
        assert pre.home_pre != ELO_INIT or pre.away_pre != ELO_INIT  # ratings moved through season 2024
        assert 0.0 < pre.p_home < 1.0


def test_elo_module_has_no_shuffling_or_cv_helpers():
    import inspect
    src = inspect.getsource(elo_mod)
    for word in ("KFold", "train_test_split", "shuffle"):
        assert word not in src


def test_default_call_matches_explicit_nfl_constants_and_keywords_change_the_result():
    games = [_g("g1", 2023, "AAA", "BBB", 27, 17), _g("g2", 2023, "AAA", "CCC", 20, 30),
             _g("g3", 2024, "BBB", "AAA", 13, 10), _g("g4", 2024, "AAA", "BBB", 21, 24)]
    default = compute_elo(games)
    explicit = compute_elo(games, k=ELO_K, hfa=ELO_HFA, season_carry=SEASON_CARRY)
    assert default == explicit
    # the first game of every team still uses the stored NFL expectation
    assert default["g1"].p_home == pytest.approx(1 / (1 + 10 ** (-ELO_HFA / 400)))
    assert compute_elo(games, hfa=100.0)["g1"].p_home > default["g1"].p_home
    assert compute_elo(games, k=40.0)["g2"].home_pre != default["g2"].home_pre
    assert compute_elo(games, season_carry=0.5)["g3"].home_pre != default["g3"].home_pre
