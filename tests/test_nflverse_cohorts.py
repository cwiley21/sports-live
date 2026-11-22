"""Pooled windows and cohorts over nflverse_player_game (arithmetic-checkable seeds)."""
from datetime import datetime, timedelta

from tests._pgdb import pg_engine

import pytest
from sqlalchemy.orm import sessionmaker

from src.analytics.nfl import queries as q
from src.analytics.nfl.catalog import floor_for
from src.analytics.nfl.windows import mid_rank_percentile
from src.models import NflverseAsset, NflversePlayer, NflversePlayerGame

D0 = datetime(2025, 9, 7)


@pytest.fixture
def db():
    engine = pg_engine()

    s = sessionmaker(bind=engine, expire_on_commit=False)()
    q.clear_cohort_cache()
    yield s
    s.close()


def player(db, gsis, pos):
    db.add(NflversePlayer(gsis_id=gsis, name=gsis, position=pos, position_group=pos))


def game(db, gsis, i, *, role="dropback", stype="REG", n=10, sum_epa=1.0, n_epa=None, week_gap=7):
    db.add(NflversePlayerGame(
        season=2025, season_type=stype, game_id=f"g{i:02d}", gsis_id=gsis, role=role, week=i,
        game_date=D0 + timedelta(days=week_gap * i), team="AAA", opp="BBB", n=n, sum_epa=sum_epa,
        n_epa=n if n_epa is None else n_epa, sum_succ=n * 0.5, n_succ=n, sum_cpoe=2.0, n_cpoe=n,
        sum_air=n * 8.0, n_air=n))


def test_pooled_not_mean_of_rates(db):
    player(db, "A", "QB")
    for i in range(1, 13):  # unequal n so pooling differs from averaging per-game rates
        game(db, "A", i, n=10 if i % 2 else 30, sum_epa=float(i))
    db.commit()
    row = q.pooled_window(db, 2025, "REG", "dropback", "l5")["A"]
    last5 = range(8, 13)
    ns = [10 if i % 2 else 30 for i in last5]
    assert row["games"] == 5 and row["n"] == sum(ns)
    pooled = sum(last5) / sum(ns)
    assert row["sum_epa"] / row["n_epa"] == pytest.approx(pooled)
    mean_of_rates = sum(i / n for i, n in zip(last5, ns)) / 5
    assert abs(pooled - mean_of_rates) > 1e-3


def test_own_last_n_games_with_byes(db):
    for g in ("A", "B", "C"):
        player(db, g, "QB")
    for i in range(1, 13):
        game(db, "A", i)
    for i in (1, 3, 4, 8, 9, 11, 12):  # bye weeks / missed games
        game(db, "B", i, sum_epa=float(i))
    for i in (2, 5, 6):
        game(db, "C", i)
    db.commit()
    pooled = q.pooled_window(db, 2025, "REG", "dropback", "l5")
    assert pooled["B"]["sum_epa"] == 4 + 8 + 9 + 11 + 12
    assert pooled["C"]["games"] == 3
    assert q.pooled_window(db, 2025, "REG", "dropback", "season")["A"]["games"] == 12
    assert q.games_completed(db, "B", 2025, "REG", "dropback") == 7


def test_season_types(db):
    player(db, "A", "QB")
    for i in range(1, 4):
        game(db, "A", i, sum_epa=float(i))
    for i in (4, 5):
        game(db, "A", i, stype="POST", sum_epa=100.0 * i)
    db.commit()
    both = q.pooled_window(db, 2025, "BOTH", "dropback", "l5")["A"]
    assert both["games"] == 5 and both["sum_epa"] == 1 + 2 + 3 + 400 + 500
    post = q.pooled_window(db, 2025, "POST", "dropback", "season")["A"]
    assert post["games"] == 2 and post["sum_epa"] == 900
    coh = q.cohort_for(db, "epa_per_dropback", 2025, "POST", "season", "QB")
    assert coh.all_values == {"A": pytest.approx(900 / 20)}
    assert q.cohort_for(db, "epa_per_dropback", 2025, "REG", "season", "QB").all_values["A"] == pytest.approx(6 / 30)


def test_floors_and_below_floor_subject(db):
    assert (floor_for("epa_per_dropback", "season"), floor_for("epa_per_dropback", "l10"),
            floor_for("epa_per_dropback", "l5")) == (100, 40, 20)
    player(db, "A", "QB")
    player(db, "B", "QB")
    for i in range(1, 11):
        game(db, "A", i, n=20, sum_epa=4.0)  # 200 dropbacks
    for i in range(1, 4):
        game(db, "B", i, n=10, sum_epa=9.0)  # 30 dropbacks, below 100
    db.commit()
    coh = q.cohort_for(db, "epa_per_dropback", 2025, "REG", "season", "QB")
    assert set(coh.values) == {"A"} and set(coh.all_values) == {"A", "B"}
    assert coh.floor == 100 and coh.size == 1 and coh.ns["B"] == 30
    l5 = q.cohort_for(db, "epa_per_dropback", 2025, "REG", "l5", "QB")
    assert l5.floor == 20 and set(l5.values) == {"A", "B"}  # B has 30 in L5, above 20


def test_percentiles_over_cohort(db):
    for n in (1, 2, 5):
        q.clear_cohort_cache()
        db.query(NflversePlayerGame).delete()
        db.query(NflversePlayer).delete()
        for k in range(n):
            g = f"P{k}"
            player(db, g, "QB")
            for i in range(1, 6):
                game(db, g, i, n=25, sum_epa=float(k + 1))
        db.commit()
        coh = q.cohort_for(db, "epa_per_dropback", 2025, "REG", "season", "QB")
        assert coh.size == n
        got = [mid_rank_percentile(v, coh.values.values()) for v in sorted(coh.values.values())]
        assert got == {1: [50], 2: [25, 75], 5: [10, 30, 50, 70, 90]}[n]
        low = mid_rank_percentile(coh.values["P0"], coh.values.values(), higher_better=False)
        assert low == 100 - mid_rank_percentile(coh.values["P0"], coh.values.values())


def test_peer_and_league_averages(db):
    player(db, "W1", "WR")
    player(db, "T1", "TE")
    player(db, "R1", "RB")
    for gsis, epa in (("W1", 50.0), ("T1", 100.0), ("R1", 300.0)):
        for i in range(1, 6):
            game(db, gsis, i, role="target", n=10, sum_epa=epa / 5)
    db.commit()
    peer = q.cohort_for(db, "epa_per_target", 2025, "REG", "season", "REC")
    assert set(peer.values) == {"W1", "T1"}
    assert peer.mean == pytest.approx((50 + 100) / (50 + 50))  # pooled sum/sum
    league = q.cohort_for(db, "epa_per_target", 2025, "REG", "season", q.LEAGUE)
    assert set(league.values) == {"W1", "T1", "R1"}
    assert league.mean == pytest.approx((50 + 100 + 300) / 150)
    qb = q.cohort_for(db, "epa_per_dropback", 2025, "REG", "season", q.LEAGUE)
    assert qb.mean is None and qb.size == 0  # identical cohorts: no league average


def test_cache_identity_and_generation(db):
    player(db, "A", "QB")
    for i in range(1, 8):
        game(db, "A", i, n=20)
    db.commit()
    args = (db, "epa_per_dropback", 2025, "REG", "season", "QB")
    first = q.cohort_for(*args)
    assert q.cohort_for(*args) is first
    db.add(NflverseAsset(dataset="pbp", partition="2025", generation=3, state="active"))
    db.commit()
    second = q.cohort_for(*args)
    assert second is not first and q.cohort_for(*args) is second
    q.clear_cohort_cache()
    assert q.cohort_for(*args) is not second


def test_quartiles():
    assert q.quartiles([]) is None
    assert q.quartiles([1, 2, 3, 4, 5]) == (2.0, 4.0)
