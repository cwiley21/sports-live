"""Ridge unit ratings: recovery, defense sign, as-of leakage, strict cutoff, session discipline.

All on the 4-team `seed_league`, where every pass play is exactly OFF_PASS_EPA[team] + DEF_PASS_EPA[opp]
(and the same for rush), so a ridge fit with a tiny alpha must recover the seeded differences.
"""
import numpy as np
import pandas as pd
import pytest

from src.lab.ratings import ridge_unit
from src.lab.ratings.ridge_unit import (
    PLAY_COLUMNS, filter_asof, fit_ratings_from_frame, good_defense_rank, load_game_frame,
    load_play_frame,
)
from tests.lab._league import (
    DEF_PASS_EPA, DEF_RUSH_EPA, OFF_PASS_EPA, OFF_RUSH_EPA, kickoff_for, seed_league,
)

SMALL_ALPHA = 1e-3
MIN_PLAYS = 100  # the seed league has about 800 pass plays, far below the production 5000


@pytest.fixture
def frames(lab_db):
    seed_league(lab_db)
    return load_play_frame(lab_db), load_game_frame(lab_db)


@pytest.fixture
def cutoff():
    return kickoff_for(2024, 3)  # every played game is before this


def _fit(frames, cutoff, alpha=SMALL_ALPHA, **kw):
    plays, games = frames
    return fit_ratings_from_frame(plays, games, cutoff, alpha, min_plays=MIN_PLAYS, **kw)


def _diffs(values):
    """Pairwise differences against AAA (the ridge fixes the level, only differences are meaningful)."""
    return {t: v - values["AAA"] for t, v in values.items()}


def test_frames_have_the_documented_unit_rules(frames):
    plays, games = frames
    assert list(plays.columns) == PLAY_COLUMNS
    assert set(plays["unit"]) == {"pass", "rush"}
    assert plays["epa"].notna().all()
    assert len(games) == 12
    # home flag is "the team with the ball is the home team"
    assert ((plays["posteam"] == plays["home_team"]).astype(int) == plays["home_flag"]).all()


def test_unit_rules_exclude_spikes_kneels_scrambles_and_two_point_tries(lab_db):
    """pass = dropbacks minus spikes (sacks and scrambles stay); rush = rushes minus kneels, scrambles."""
    from sqlalchemy import insert
    from src.models import NflversePlay

    seed_league(lab_db)
    base = dict(game_id="2023_01_BBB_AAA", season=2023, season_type="REG", week=1, posteam="AAA",
                defteam="BBB", home_team="AAA", away_team="BBB", epa=0.5, pass_attempt=0,
                rush_attempt=0, qb_dropback=0, sack=0, qb_scramble=0, qb_spike=0, qb_kneel=0,
                two_point_attempt=0)
    extra = [
        dict(base, play_id=9001, qb_dropback=1, sack=1),                    # sack: pass
        dict(base, play_id=9002, qb_dropback=1, qb_scramble=1, rush_attempt=1),  # scramble: pass
        dict(base, play_id=9003, qb_dropback=1, qb_spike=1),                # spike: nothing
        dict(base, play_id=9004, rush_attempt=1, qb_kneel=1),               # kneel: nothing
        dict(base, play_id=9005, rush_attempt=1),                           # designed rush: rush
        dict(base, play_id=9006, rush_attempt=1, two_point_attempt=1),      # two-point try: nothing
        dict(base, play_id=9007, rush_attempt=1, epa=None),                 # null epa: nothing
    ]
    lab_db.execute(insert(NflversePlay.__table__), extra)
    lab_db.commit()
    plays = load_play_frame(lab_db)
    seeded =plays[(plays["game_id"] == "2023_01_BBB_AAA") & (plays["posteam"] == "AAA")]
    # 40 seeded pass + sack + scramble, 25 seeded rush + one designed rush
    assert (seeded["unit"] == "pass").sum() == 42
    assert (seeded["unit"] == "rush").sum() == 26


def test_coefficient_order_recovers_the_seeded_strengths(frames, cutoff):
    fit = _fit(frames, cutoff)
    assert fit is not None
    for unit, off_true, def_true in (("pass", OFF_PASS_EPA, DEF_PASS_EPA), ("rush", OFF_RUSH_EPA, DEF_RUSH_EPA)):
        off_rank = sorted(fit.off[unit], key=fit.off[unit].get, reverse=True)
        assert off_rank == sorted(off_true, key=off_true.get, reverse=True)
        def_rank = sorted(fit.defense[unit], key=fit.defense[unit].get)
        assert def_rank == sorted(def_true, key=def_true.get)
        # the differences between teams (not the arbitrary level) match the seeded constants
        got_off, want_off = _diffs(fit.off[unit]), _diffs(off_true)
        got_def, want_def = _diffs(fit.defense[unit]), _diffs(def_true)
        for team in off_true:
            assert got_off[team] == pytest.approx(want_off[team], abs=2e-3)
            assert got_def[team] == pytest.approx(want_def[team], abs=2e-3)
    assert abs(fit.home["pass"]) < 2e-3 and abs(fit.home["rush"]) < 2e-3  # seeded EPA has no home edge


def test_pitfall_9_lower_defense_coefficient_is_the_better_defense(frames, cutoff):
    """AAA is seeded with the best defense (most negative EPA allowed): it must rank first."""
    fit = _fit(frames, cutoff)
    for unit, truth in (("pass", DEF_PASS_EPA), ("rush", DEF_RUSH_EPA)):
        best_seeded = min(truth, key=truth.get)
        assert best_seeded == "AAA"
        ranked = good_defense_rank(fit, unit)
        assert ranked[0][0] == "AAA"
        assert ranked[-1][0] == "DDD"  # seeded weakest defense (allows the most)
        values = [v for _, v in ranked]
        assert values == sorted(values)  # ascending: lower is better
        assert fit.defense[unit]["AAA"] < fit.defense[unit]["DDD"]


def test_matches_the_closed_form_ridge_solution(frames, cutoff):
    """The sparse solver gives the textbook answer: (Xc'Xc + alpha I) beta = Xc'yc, intercept free."""
    plays, _ = frames
    alpha = 25.0
    fit = _fit(frames, cutoff, alpha=alpha)
    p = filter_asof(plays, cutoff)
    p = p[p["unit"] == "pass"]
    teams = fit.teams
    idx = {t: i for i, t in enumerate(teams)}
    x = ridge_unit._design_matrix(p["posteam"].map(idx).to_numpy(), p["defteam"].map(idx).to_numpy(),
                                  p["home_flag"].to_numpy(), len(teams)).toarray()
    y = p["epa"].to_numpy()
    xc, yc = x - x.mean(axis=0), y - y.mean()
    beta = np.linalg.solve(xc.T @ xc + alpha * np.eye(xc.shape[1]), xc.T @ yc)
    nt = len(teams)
    for t, i in idx.items():
        assert fit.off["pass"][t] == pytest.approx(beta[i], abs=1e-7)
        assert fit.defense["pass"][t] == pytest.approx(beta[nt + i], abs=1e-7)
    assert fit.home["pass"] == pytest.approx(beta[2 * nt], abs=1e-7)
    assert fit.intercept["pass"] == pytest.approx(y.mean() - x.mean(axis=0) @ beta, abs=1e-7)


def test_larger_alpha_shrinks_the_coefficients(frames, cutoff):
    loose, tight = _fit(frames, cutoff, alpha=1e-3), _fit(frames, cutoff, alpha=2000.0)
    spread = lambda f: max(f.off["pass"].values()) - min(f.off["pass"].values())  # noqa: E731
    assert spread(tight) < spread(loose)


def test_asof_poisoning_later_rows_cannot_change_the_fit(frames):
    """Garbage in every play and score at or after the cutoff leaves every number identical."""
    plays, games = frames
    cutoff = kickoff_for(2024, 2)
    clean = fit_ratings_from_frame(plays, games, cutoff, SMALL_ALPHA, min_plays=MIN_PLAYS)
    assert clean is not None

    rng = np.random.default_rng(7)
    bad_plays, bad_games = plays.copy(), games.copy()
    late_p = (bad_plays["kickoff_utc"] >= cutoff).to_numpy()
    late_g = (bad_games["kickoff_utc"] >= cutoff).to_numpy()
    assert late_p.any() and late_g.any()
    bad_plays.loc[late_p, "epa"] = rng.normal(0, 50, late_p.sum())
    bad_games.loc[late_g, "home_score"] = rng.integers(0, 80, late_g.sum())
    bad_games.loc[late_g, "away_score"] = rng.integers(0, 80, late_g.sum())
    poisoned = fit_ratings_from_frame(bad_plays, bad_games, cutoff, SMALL_ALPHA, min_plays=MIN_PLAYS)

    assert poisoned is not None
    for unit in ("pass", "rush"):
        for team in clean.teams:
            assert poisoned.off[unit][team] == pytest.approx(clean.off[unit][team], abs=1e-12)
            assert poisoned.defense[unit][team] == pytest.approx(clean.defense[unit][team], abs=1e-12)
        assert poisoned.intercept[unit] == pytest.approx(clean.intercept[unit], abs=1e-12)
        assert poisoned.home[unit] == pytest.approx(clean.home[unit], abs=1e-12)
    for field in ("a", "b", "resid_sd", "win_coef", "win_intercept", "n_pass_pg", "n_rush_pg"):
        assert getattr(poisoned, field) == pytest.approx(getattr(clean, field), abs=1e-12)

    # and the filtered training frames really hold nothing at or after the cutoff
    assert (filter_asof(plays, cutoff)["kickoff_utc"] < cutoff).all()
    assert (filter_asof(games, cutoff)["kickoff_utc"] < cutoff).all()


def test_the_cutoff_is_strict(frames):
    plays, games = frames
    cutoff = kickoff_for(2024, 2)
    kept = filter_asof(games, cutoff)
    assert cutoff not in set(kept["kickoff_utc"])  # a kickoff exactly at the cutoff is excluded
    assert kickoff_for(2024, 1) in set(kept["kickoff_utc"])
    assert not set(filter_asof(plays, cutoff)["game_id"]) & set(games.loc[games["kickoff_utc"] == cutoff, "game_id"])
    one_second_later = cutoff + pd.Timedelta(seconds=1)
    assert cutoff in set(filter_asof(games, one_second_later)["kickoff_utc"])


def test_null_kickoff_falls_back_to_gameday_before_the_cutoff_date():
    frame = pd.DataFrame({
        "kickoff_utc": pd.to_datetime([None, None, None], utc=True),
        "gameday": pd.to_datetime(["2024-09-07", "2024-09-08", "2024-09-09"]),
        "x": [1, 2, 3],
    })
    cutoff = pd.Timestamp("2024-09-08 17:00", tz="UTC").to_pydatetime()
    assert list(filter_asof(frame, cutoff)["x"]) == [1]  # gameday strictly before the cutoff's date


def test_fewer_than_min_plays_returns_none(frames, cutoff):
    plays, games = frames
    assert fit_ratings_from_frame(plays, games, cutoff, 25.0, min_plays=10**6) is None
    assert fit_ratings_from_frame(plays, games, cutoff, 25.0) is None  # default 5000: the seed is tiny
    assert fit_ratings_from_frame(plays, games, kickoff_for(2023, 1), 25.0, min_plays=MIN_PLAYS) is None


def test_result_counts(frames, cutoff):
    fit = _fit(frames, cutoff)
    assert fit.n_games == 10 and fit.n_train_games == 10
    assert fit.n_pass_pg == pytest.approx(40.0) and fit.n_rush_pg == pytest.approx(25.0)
    assert fit.n_plays == {"pass": 800, "rush": 500}
    assert set(fit.teams) == {"AAA", "BBB", "CCC", "DDD"}


def test_loaders_leave_no_open_transaction(lab_db):
    """X-1: the Session holds no transaction when a frame is handed back for CPU-bound work."""
    seed_league(lab_db)
    assert not lab_db.in_transaction()
    load_play_frame(lab_db)
    assert not lab_db.in_transaction()
    load_game_frame(lab_db)
    assert not lab_db.in_transaction()
    # a read transaction that is already open when the loader is called is ended too
    lab_db.execute(ridge_unit.text("SELECT 1"))
    assert lab_db.in_transaction()
    load_game_frame(lab_db)
    assert not lab_db.in_transaction()


def test_max_season_limits_what_is_read(lab_db):
    seed_league(lab_db)
    assert set(load_play_frame(lab_db, max_season=2023)["season"]) == {2023}
    assert set(load_game_frame(lab_db, max_season=2023)["season"]) == {2023}
    assert set(load_play_frame(lab_db)["season"]) == {2023, 2024}


# ---------------------------------------------------------------------------
# tune.py: alpha chosen on pre-reporting seasons only (Pitfall 8)
# ---------------------------------------------------------------------------

def _tune_kwargs():
    return dict(min_plays=MIN_PLAYS, alphas=(5, 25, 200))


def test_tune_returns_one_row_per_alpha(lab_db):
    from src.lab.ratings import tune as tune_mod

    seed_league(lab_db)
    table = tune_mod.tune(lab_db, test_season=2024, max_season=2024, **_tune_kwargs())
    assert sorted(table) == [5.0, 25.0, 200.0]
    for row in table.values():
        assert row["folds"] == 2  # 2024 weeks 1 and 2 have plays; week 3 is unplayed
        assert row["mse_total"] >= 0 and row["n_pass"] > 0 and row["n_rush"] > 0
    # the seed EPA is exactly additive, so shrinking harder can only hurt
    assert table[5.0]["mse_total"] < table[25.0]["mse_total"] < table[200.0]["mse_total"]
    assert tune_mod.select_alpha(table) == 5.0


def test_tune_default_grid_and_window_are_the_planned_ones():
    import inspect

    from src.lab.ratings import tune as tune_mod

    assert tune_mod.ALPHA_GRID == (5, 10, 25, 50, 100, 200)
    params = inspect.signature(tune_mod.tune).parameters
    assert params["max_season"].default == 2017 and params["test_season"].default == 2017
    assert ridge_unit.ALPHA_SELECTED in tune_mod.ALPHA_GRID


def test_tune_reads_nothing_after_max_season(lab_db, monkeypatch):
    from src.lab.ratings import tune as tune_mod

    seed_league(lab_db)  # holds 2023 AND 2024
    seen = []
    real = tune_mod.fit_ratings_from_frame

    def spy(plays, games, cutoff, alpha, **kw):
        seen.append((int(plays["season"].max()), int(games["season"].max())))
        return real(plays, games, cutoff, alpha, **kw)

    monkeypatch.setattr(tune_mod, "fit_ratings_from_frame", spy)
    tune_mod.tune(lab_db, test_season=2023, max_season=2023, **_tune_kwargs())
    assert seen and all(p <= 2023 and g <= 2023 for p, g in seen)
    with pytest.raises(ValueError):
        tune_mod.tune(lab_db, test_season=2024, max_season=2023, **_tune_kwargs())


def test_tune_loaders_leave_no_open_transaction_when_the_first_fold_starts(lab_db, monkeypatch):
    from sqlalchemy import select

    from src.lab.ratings import tune as tune_mod
    from src.models import NflverseGame

    seed_league(lab_db)
    flags = []
    real = tune_mod.fit_ratings_from_frame

    def spy(*args, **kwargs):
        flags.append(lab_db.in_transaction())
        return real(*args, **kwargs)

    monkeypatch.setattr(tune_mod, "fit_ratings_from_frame", spy)
    lab_db.execute(select(NflverseGame.game_id).limit(1))  # a read transaction is open before tune
    assert lab_db.in_transaction()
    tune_mod.tune(lab_db, test_season=2024, max_season=2024, **_tune_kwargs())
    assert flags and not any(flags)


def test_tune_folds_train_only_on_earlier_plays(lab_db, monkeypatch):
    """Garbage EPA in the held-out week changes that week's error, never the coefficients fitted for it."""
    from src.lab.ratings import tune as tune_mod

    seed_league(lab_db)
    plays, games = load_play_frame(lab_db), load_game_frame(lab_db)
    week2 = kickoff_for(2024, 2)

    def run(frame):
        fits = {}
        real = tune_mod.fit_ratings_from_frame

        def spy(p, g, cutoff, alpha, **kw):
            fit = real(p, g, cutoff, alpha, **kw)
            fits[(cutoff, alpha)] = fit
            return fit

        monkeypatch.setattr(tune_mod, "fit_ratings_from_frame", spy)
        table = tune_mod.tune_frames(frame, games, test_season=2024, **_tune_kwargs())
        monkeypatch.setattr(tune_mod, "fit_ratings_from_frame", real)
        return fits, table

    clean_fits, clean_table = run(plays)
    bad = plays.copy()
    held = ((bad["season"] == 2024) & (bad["week"] == 2)).to_numpy()
    assert held.any()
    bad.loc[held, "epa"] = np.random.default_rng(5).normal(0, 20, held.sum())
    bad_fits, bad_table = run(bad)

    assert clean_fits.keys() == bad_fits.keys()
    for key in clean_fits:  # the fits for week 1 and week 2 both end before week 2's plays
        for unit in ("pass", "rush"):
            for team in clean_fits[key].teams:
                assert bad_fits[key].off[unit][team] == pytest.approx(clean_fits[key].off[unit][team], abs=1e-12)
                assert bad_fits[key].defense[unit][team] == pytest.approx(clean_fits[key].defense[unit][team], abs=1e-12)
    assert any(cutoff == week2 for cutoff, _ in clean_fits)
    for alpha in clean_table:
        assert bad_table[alpha]["mse_total"] > clean_table[alpha]["mse_total"] + 1.0  # only the error moved


def test_select_alpha_ties_go_to_the_larger_alpha():
    from src.lab.ratings import tune as tune_mod

    def row(total):
        return {"mse_pass": total, "mse_rush": total, "mse_total": total}

    table = {5.0: row(0.30), 25.0: row(0.25), 50.0: row(0.25 + 1e-14), 100.0: row(0.26),
             200.0: row(float("nan"))}
    assert tune_mod.select_alpha(table) == 50.0
    assert set(tune_mod.grid_for_storage(table)) == {"5", "25", "50", "100", "200"}
    assert tune_mod.grid_for_storage(table)["200"]["mse_total"] is None
    assert "mse_total" in tune_mod.format_table(table)
