"""build_pass_rush: rusher-count buckets that tie out to the totals and the team rollup."""
from tests._pgdb import pg_engine

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from src.analytics.nfl import spatial_queries as sq
from src.models import (
    NflverseAsset, NflverseFtnPlay, NflverseGame, NflverseParticipation, NflversePlay, NflverseTeamGame,
)
from src.nflverse import rollup

T0 = datetime(2026, 1, 5)
T1 = datetime(2026, 2, 1)  # activated_at differs from release_updated_at so the field is pinned


@pytest.fixture
def db():
    s = sessionmaker(bind=pg_engine(), expire_on_commit=False)()
    yield s
    s.close()


def _play(gid, pid, season, pos, dfn, qb, epa, rushers="none", **kw):
    """One pbp row. rushers: 'none' = no FTN row, None = FTN row with NULL rushers, int = charted."""
    base = dict(game_id=gid, play_id=pid, season=season, season_type="REG", week=1, posteam=pos,
                defteam=dfn, play_type="pass", qb_dropback=1, pass_attempt=1, sack=0, complete_pass=0,
                two_point_attempt=0, epa=epa, id=qb, passer_player_id=qb)
    base.update(kw)
    return NflversePlay(**base), rushers


def seed_pass_rush(db, A="AAA", B="BBB"):
    """2022 game with every edge case, an incomplete 2022 game, and a 2021 game with no charting."""
    g22, g21, gx = "2022_01_AAA_BBB", "2021_01_AAA_BBB", "2022_02_AAA_BBB"
    for gid, season, week, score in ((g22, 2022, 1, 20), (g21, 2021, 1, 17), (gx, 2022, 2, None)):
        db.add(NflverseGame(game_id=gid, season=season, season_type="REG", week=week, home_team=B,
                            away_team=A, home_score=score, away_score=10))
    rows = [
        _play(g22, 1, 2022, A, B, "Q1", 0.5, 4, complete_pass=1),
        _play(g22, 2, 2022, A, B, "Q1", -0.3, 5),
        _play(g22, 3, 2022, A, B, "Q1", -1.0, 6, sack=1, pass_attempt=0),
        _play(g22, 4, 2022, A, B, "Q1", 0.2, 3, play_type="run", qb_scramble=1, pass_attempt=0,
              passer_player_id=None),
        _play(g22, 5, 2022, A, B, "Q1", 0.1),
        _play(g22, 6, 2022, A, B, "Q1", 0.3, None),
        _play(g22, 7, 2022, A, B, "Q1", 0.9, 4, qb_dropback=0, play_type="run", pass_attempt=0),
        _play(g22, 8, 2022, B, A, "Q2", 1.0, 4, complete_pass=1),
        _play(g22, 9, 2022, B, A, "Q2", 0.0, 12),
        _play(g22, 10, 2022, B, A, "Q2", 2.0, 4, two_point_attempt=1),
        _play(gx, 1, 2022, A, B, "Q1", 5.0, 4),
        _play(g21, 1, 2021, A, B, "Q1", 0.4, complete_pass=1),
        _play(g21, 2, 2021, A, B, "Q1", -0.2),
    ]
    for play, rushers in rows:
        db.add(play)
        if rushers != "none":
            db.add(NflverseFtnPlay(game_id=play.game_id, play_id=play.play_id, season=play.season,
                                   n_pass_rushers=rushers))
    for pid, pressed in ((1, 0), (2, 1), (3, 1)):
        db.add(NflverseParticipation(nflverse_game_id=g22, play_id=pid, season=2022, was_pressure=pressed))
    # NflverseAsset partition is the bare season (production format), one row per dataset.
    for ds in ("pbp", "ftn", "participation"):
        if db.get(NflverseAsset, (ds, "2022")) is None:
            db.add(NflverseAsset(dataset=ds, partition="2022", sha256="a", state="active",
                                 activated_at=T1, release_updated_at=T0 if ds == "pbp" else T0 - timedelta(days=3)))
    # a stats asset for the same season must not leak into source_as_of
    if db.get(NflverseAsset, ("stats", "2022")) is None:
        db.add(NflverseAsset(dataset="stats", partition="2022", sha256="a", state="active",
                             activated_at=T1, release_updated_at=T0 + timedelta(days=30)))
    db.commit()


def _sums(buckets):
    # None means "not charted" (pre-FTN season), never zero: it is left out of the sum
    return {k: sum(b[k] for b in buckets if b[k] is not None)
            for k in ("dropbacks", "attempts", "completions", "epa_sum")}


def _by_key(buckets):
    return {b["key"]: b for b in buckets}


def _assert_ties(buckets, total):
    s = _sums(buckets)
    assert [b["key"] for b in buckets] == ["3_or_fewer", "4", "5_plus", "not_charted"]
    for k in ("dropbacks", "attempts", "completions"):
        assert s[k] == total[k]
    assert s["epa_sum"] == pytest.approx(total["epa_sum"])


def test_buckets_sum_to_total_subject(db):
    seed_pass_rush(db)
    r = sq.build_pass_rush(db, "defense", "BBB", 2022, "REG")
    b = _by_key(r["buckets"])
    _assert_ties(r["buckets"], r["total"])
    # plays 1..6 are dropbacks; attempts exclude the sack and the scramble
    assert r["total"]["dropbacks"] == 6 and r["total"]["attempts"] == 4
    assert r["total"]["completions"] == 1
    assert (b["3_or_fewer"]["dropbacks"], b["4"]["dropbacks"], b["5_plus"]["dropbacks"],
            b["not_charted"]["dropbacks"]) == (1, 1, 2, 2)
    assert b["4"]["epa_per_dropback"] == pytest.approx(0.5)
    assert b["not_charted"]["epa_per_dropback"] == pytest.approx(0.2)  # (0.1 + 0.3) / 2
    assert r["total"]["epa_sum"] == pytest.approx(0.5 - 0.3 - 1.0 + 0.2 + 0.1 + 0.3)


def test_buckets_sum_to_total_league(db):
    seed_pass_rush(db)
    r = sq.build_pass_rush(db, "defense", "BBB", 2022, "REG")
    _assert_ties(r["league"], r["league_total"])
    # league adds AAA's defense: play 8 (4 rushers) and play 9 (12 rushers -> not_charted); two-point out
    assert r["league_total"]["dropbacks"] == 8
    lb = _by_key(r["league"])
    assert lb["4"]["dropbacks"] == 2 and lb["not_charted"]["dropbacks"] == 3
    assert r["league_total"]["completions"] == 2
    # direct unbucketed count of all completed-game dropbacks
    direct = db.execute(select(NflversePlay).where(
        NflversePlay.season == 2022, NflversePlay.qb_dropback == 1, NflversePlay.two_point_attempt == 0,
        NflversePlay.game_id == "2022_01_AAA_BBB")).scalars().all()
    assert len(direct) == r["league_total"]["dropbacks"]


def test_pre_ftn_season_all_not_charted_with_none_rates(db):
    seed_pass_rush(db)
    r = sq.build_pass_rush(db, "defense", "BBB", 2021, "REG")
    b = _by_key(r["buckets"])
    for k in ("3_or_fewer", "4", "5_plus"):
        # not charted before FTN: null counts, not zeros (SC2)
        for f in ("dropbacks", "attempts", "completions", "epa_sum", "epa_per_dropback",
                  "pressure_dropbacks", "pressure_n"):
            assert b[k][f] is None, (k, f)
    assert b["not_charted"]["attempts"] == 2 and b["not_charted"]["completions"] == 1
    assert all(x["dropbacks"] is None for x in r["league"][:3])
    assert r["total"]["dropbacks"] == 2
    assert b["not_charted"]["dropbacks"] == 2 and b["not_charted"]["epa_per_dropback"] == pytest.approx(0.1)
    assert r["attribution"]["ftn"] is False
    _assert_ties(r["buckets"], r["total"])


def test_total_matches_team_game_dropbacks(db):
    seed_pass_rush(db)
    rollup.rebuild_season(db, 2022)
    db.commit()
    for team, kind in (("BBB", "defense"), ("AAA", "defense"), ("AAA", "offense"), ("BBB", "offense")):
        side = "def" if kind == "defense" else "off"
        want = db.execute(select(NflverseTeamGame.dropbacks).where(
            NflverseTeamGame.season == 2022, NflverseTeamGame.team == team,
            NflverseTeamGame.side == side)).scalar()
        assert sq.build_pass_rush(db, kind, team, 2022, "REG")["total"]["dropbacks"] == want


def test_pressure_none_without_participation(db):
    seed_pass_rush(db)
    with_p = sq.build_pass_rush(db, "defense", "BBB", 2022, "REG")
    b = _by_key(with_p["buckets"])
    assert b["4"]["pressure_n"] == 1 and b["4"]["pressure_dropbacks"] == 0
    assert b["5_plus"]["pressure_dropbacks"] == 2 and b["5_plus"]["pressure_n"] == 2
    assert "NGS" in with_p["source_note"] and with_p["attribution"]["ngs"] is True
    without = sq.build_pass_rush(db, "defense", "BBB", 2021, "REG")
    assert all(x["pressure_dropbacks"] is None and x["pressure_n"] is None for x in without["buckets"])
    assert without["source_note"] is None and without["attribution"]["ngs"] is False


def test_qb_kind(db):
    seed_pass_rush(db)
    r = sq.build_pass_rush(db, "qb", "Q1", None, "REG")
    assert r["season"] == 2022 and r["seasons"] == [2022, 2021]
    assert r["total"]["dropbacks"] == 6  # the scramble counts for the QB
    _assert_ties(r["buckets"], r["total"])
    assert r["league_total"]["dropbacks"] == 8
    assert r["attribution"]["ftn"] is True
    # max release_updated_at over pbp/ftn/participation for the season; stats (T0 + 30d) is excluded
    assert r["attribution"]["source_as_of"] == T0.isoformat()
    assert r["available"] is True and r["last_completed_season"] == 2021  # 2022 has an unscored game


def test_unknown_subject_and_bad_inputs(db):
    seed_pass_rush(db)
    assert sq.build_pass_rush(db, "defense", "ZZZ", None) is None
    assert sq.build_pass_rush(db, "qb", "nobody", 2022) is None
    with pytest.raises(ValueError):
        sq.build_pass_rush(db, "other", "BBB", 2022)
    both = sq.build_pass_rush(db, "defense", "BBB", 2022, "both")
    assert both["season_type"] == "BOTH" and both["total"]["dropbacks"] == 6


def test_season_without_subject_plays_is_unavailable(db):
    seed_pass_rush(db)
    r = sq.build_pass_rush(db, "qb", "Q2", 2021, "REG")  # Q2 only played 2022
    assert r["available"] is False and r["last_completed_season"] == 2021
    assert r["total"]["dropbacks"] == 0
    assert sq.build_pass_rush(db, "qb", "Q2", 2022, "REG")["available"] is True


def _set_ftn(db, pid, hash_, box, game="2022_01_AAA_BBB"):
    row = db.get(NflverseFtnPlay, (game, pid))
    row.starting_hash, row.n_defense_box = hash_, box
    db.commit()


def test_charting_pass_rush_subject_only(db):
    seed_pass_rush(db)
    for pid, h, box in ((1, "L", 6), (2, "L", 8), (3, "0", None), (8, "R", 4)):
        _set_ftn(db, pid, h, box)
    r = sq.build_pass_rush(db, "qb", "Q1", 2022, "REG")
    c = r["charting"]
    assert (c["hash_l"], c["hash_m"], c["hash_r"]) == (2, 0, 0)   # play 8 belongs to Q2; '0' ignored
    assert c["most_common_hash"] == "L" and c["hash_tied"] is False
    assert c["box_avg"] == pytest.approx(7.0) and c["box_n"] == 2
    assert r["attribution"]["ftn"] is True
    assert set(c) == {"hash_l", "hash_m", "hash_r", "most_common_hash", "hash_tied", "box_avg", "box_n"}


def test_charting_pass_rush_not_charted_pre_2022(db):
    seed_pass_rush(db)
    r = sq.build_pass_rush(db, "qb", "Q1", 2021, "REG")
    c = r["charting"]
    assert c["hash_l"] is None and c["most_common_hash"] is None and c["hash_tied"] is False
    assert c["box_avg"] is None and c["box_n"] == 0
    assert r["attribution"]["ftn"] is False


def test_charting_pass_rush_ftn_true_with_only_zero_hash(db):
    seed_pass_rush(db)
    r = sq.build_pass_rush(db, "qb", "Q1", 2022, "REG")
    c = r["charting"]   # seeded FTN rows carry rushers only: hash counts 0, box_n 0, but rows matched
    assert (c["hash_l"], c["hash_m"], c["hash_r"]) == (0, 0, 0) and c["box_n"] == 0
    assert c["most_common_hash"] is None and c["box_avg"] is None
    assert r["attribution"]["ftn"] is True


def test_charting_pass_rush_suppressed_below_minimum_matched_plays(db):
    seed_pass_rush(db)
    _set_ftn(db, 8, "L", 6)
    _set_ftn(db, 9, "L", 8)
    c = sq.build_pass_rush(db, "qb", "Q2", 2022, "REG")["charting"]   # Q2 has two matched plays
    assert c == {"hash_l": None, "hash_m": None, "hash_r": None, "most_common_hash": None,
                 "hash_tied": False, "box_avg": None, "box_n": 0}
