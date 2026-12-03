"""build_coverage_pass_rush: coverage x rusher-bucket cells that reconcile with build_pass_rush."""
from tests._pgdb import pg_engine

from datetime import datetime, timedelta

import pytest
from sqlalchemy.orm import sessionmaker

from src.analytics.nfl import spatial_queries as sq
from src.models import (
    NflverseAsset, NflverseFtnPlay, NflverseGame, NflverseParticipation, NflversePlay,
)

T0 = datetime(2026, 1, 5)
T1 = datetime(2026, 2, 1)
NOTE = "Compare 2022 and 2023 with care: the nflverse source changes from NGS to FTN at that boundary."
BUCKET_KEYS = ["3_or_fewer", "4", "5_plus", "not_charted"]


@pytest.fixture
def db():
    s = sessionmaker(bind=pg_engine(), expire_on_commit=False)()
    yield s
    s.close()


def _play(gid, pid, season, pos, dfn, qb, epa, **kw):
    base = dict(game_id=gid, play_id=pid, season=season, season_type="REG", week=1, posteam=pos,
                defteam=dfn, play_type="pass", qb_dropback=1, pass_attempt=1, sack=0, complete_pass=0,
                interception=0, two_point_attempt=0, epa=epa, id=qb, passer_player_id=qb)
    base.update(kw)
    return NflversePlay(**base)


def _game(db, gid, season, score=20, A="AAA", B="BBB"):
    db.add(NflverseGame(game_id=gid, season=season, season_type="REG", week=1, home_team=B,
                        away_team=A, home_score=score, away_score=10))


def seed_coverage(db, A="AAA", B="BBB"):
    g22 = "2022_01_AAA_BBB"
    for gid, season, score in ((g22, 2022, 20), ("2017_01_AAA_BBB", 2017, 20), ("2018_01_AAA_BBB", 2018, 20),
                               ("2023_01_AAA_BBB", 2023, 20), ("2025_01_AAA_BBB", 2025, 20),
                               ("2026_01_AAA_BBB", 2026, None)):
        _game(db, gid, season, score)
    # (pid, pos, def, qb, epa, play kwargs, ftn rushers or "none", participation or None)
    # participation = (coverage, man_zone, rushers); None means no participation row
    rows = [
        (1, A, B, "Q1", 0.5, dict(complete_pass=1), 5, ("COVER_1", "MAN_COVERAGE", 4)),
        (2, A, B, "Q1", -0.3, {}, 4, ("COVER_1", "MAN_COVERAGE", 5)),
        (3, A, B, "Q1", -1.0, dict(sack=1, pass_attempt=0), 4, ("COVER_1", "MAN_COVERAGE", 6)),
        (4, A, B, "Q1", 0.2, dict(interception=1), 4, ("COVER_3", "ZONE_COVERAGE", 3)),
        (5, A, B, "Q1", 0.1, {}, 4, ("COVER_3", "ZONE_COVERAGE", 12)),
        (6, A, B, "Q1", 0.3, dict(complete_pass=1), 4, ("COVER_3", "ZONE_COVERAGE", None)),
        (7, A, B, "Q1", 0.4, {}, "none", ("2_MAN", "MAN_COVERAGE", None)),
        (8, A, B, "Q1", 0.4, {}, "none", ("2_MAN", "ZONE_COVERAGE", None)),
        (9, A, B, "Q1", 0.0, {}, "none", ("COMBO", "OTHER", 4)),
        (10, A, B, "Q1", 1.0, {}, "none", (None, None, 4)),
        (11, A, B, "Q1", 2.0, {}, "none", None),
        (12, B, A, "Q2", 0.6, {}, 4, ("PREVENT", "ZONE_COVERAGE", 3)),
        (13, B, A, "Q2", 0.7, {}, 4, ("COVER_1", "MAN_COVERAGE", 4)),
        (14, A, B, "Q1", 0.9, dict(qb_dropback=0, play_type="run", pass_attempt=0), "none",
         ("COVER_1", "MAN_COVERAGE", 4)),
        (15, A, B, "Q1", 3.0, dict(two_point_attempt=1), "none", ("COVER_1", "MAN_COVERAGE", 4)),
    ]
    for pid, pos, dfn, qb, epa, kw, ftn, part in rows:
        db.add(_play(g22, pid, 2022, pos, dfn, qb, epa, **kw))
        if ftn != "none":
            db.add(NflverseFtnPlay(game_id=g22, play_id=pid, season=2022, n_pass_rushers=ftn,
                                   starting_hash="L", n_defense_box=6))
        if part is not None:
            cov, mz, rushers = part
            db.add(NflverseParticipation(nflverse_game_id=g22, play_id=pid, season=2022,
                                         defense_coverage_type=cov, defense_man_zone_type=mz,
                                         number_of_pass_rushers=rushers))
    # other seasons: 2017 has dropbacks but no participation; later seasons are labelled
    mini = {2017: [None, None], 2018: ["COVER_3", "COVER_3"], 2023: ["COVER_1", "COVER_1"],
            2025: ["COVER_3", "COVER_3", "2_MAN"]}
    for season, covs in mini.items():
        gid = f"{season}_01_AAA_BBB"
        for i, cov in enumerate(covs, start=1):
            db.add(_play(gid, i, season, A, B, "Q1", 0.1 * i))
            if cov is not None:
                db.add(NflverseParticipation(nflverse_game_id=gid, play_id=i, season=season,
                                             defense_coverage_type=cov, defense_man_zone_type="ZONE_COVERAGE",
                                             number_of_pass_rushers=4))
    db.add(_play("2026_01_AAA_BBB", 1, 2026, A, B, "Q1", 0.5))
    for season in (2018, 2022, 2023, 2025):
        for ds in ("pbp", "ftn", "participation"):
            if db.get(NflverseAsset, (ds, str(season))) is None:
                db.add(NflverseAsset(dataset=ds, partition=str(season), sha256="a", state="active",
                                     activated_at=T1, release_updated_at=T0 - timedelta(days=3)))
    db.commit()


def _cov(r):
    return {c["key"]: c for c in r["coverages"]}


def _b(c, league=False):
    return {b["key"]: b for b in c["league_buckets" if league else "buckets"]}


def test_reconcile_with_pass_rush_totals(db):
    seed_coverage(db)
    r = sq.build_coverage_pass_rush(db, "defense", "BBB", 2022)
    pr = sq.build_pass_rush(db, "defense", "BBB", 2022)
    assert r["total"]["dropbacks"] == pr["total"]["dropbacks"] == 11
    labelled = sum(c["dropbacks"] for c in r["coverages"])
    assert labelled + r["unlabelled_dropbacks"] == r["total"]["dropbacks"]
    assert r["unlabelled_dropbacks"] == 2
    for k in ("attempts", "completions"):
        assert r["total"][k] == pr["total"][k]
    assert r["total"]["epa_sum"] == pytest.approx(pr["total"]["epa_sum"])
    assert r["total"]["sacks"] == 1 and r["total"]["interceptions"] == 1
    assert r["league_total"]["dropbacks"] == pr["league_total"]["dropbacks"] == 13


def test_bucket_sums_and_order(db):
    seed_coverage(db)
    r = sq.build_coverage_pass_rush(db, "defense", "BBB", 2022)
    for c in r["coverages"]:
        assert [b["key"] for b in c["buckets"]] == BUCKET_KEYS
        assert sum(b["dropbacks"] or 0 for b in c["buckets"]) == c["dropbacks"]
    c3 = _b(_cov(r)["cover-3"])
    assert (c3["3_or_fewer"]["dropbacks"], c3["4"]["dropbacks"], c3["5_plus"]["dropbacks"],
            c3["not_charted"]["dropbacks"]) == (1, 0, 0, 2)  # rusher 12 and NULL are not charted


def test_not_charted_guard(db):
    seed_coverage(db)
    r = sq.build_coverage_pass_rush(db, "defense", "BBB", 2022)
    two = _cov(r)["2-man"]
    assert two["not_charted"] == 2 and two["charted_dropbacks"] == 0
    b = _b(two)
    assert b["not_charted"]["dropbacks"] == 2
    for k in ("3_or_fewer", "4", "5_plus"):
        assert b[k]["dropbacks"] is None
    c1 = _b(_cov(r)["cover-1"])
    assert c1["3_or_fewer"]["dropbacks"] == 0  # charted coverage: an empty bucket is a real zero
    assert _cov(r)["cover-1"]["charted_dropbacks"] == 3


def test_bucket_comes_from_participation_not_ftn(db):
    seed_coverage(db)
    c1 = _b(_cov(sq.build_coverage_pass_rush(db, "defense", "BBB", 2022))["cover-1"])
    # play 1: FTN 5, participation 4 -> bucket 4; play 2: FTN 4, participation 5 -> 5_plus
    assert c1["4"]["dropbacks"] == 1 and c1["5_plus"]["dropbacks"] == 2


def test_usage_share_over_labelled(db):
    seed_coverage(db)
    r = sq.build_coverage_pass_rush(db, "defense", "BBB", 2022)
    assert sum(c["usage_share"] for c in r["coverages"]) == pytest.approx(1.0)
    c1 = _cov(r)["cover-1"]
    assert c1["usage_share"] == pytest.approx(3 / 9)
    keys = [c["key"] for c in r["coverages"]]
    assert keys == ["cover-1", "cover-3", "2-man", "combo"]  # dropbacks desc then key


def test_labels_and_keys(db):
    seed_coverage(db)
    r = sq.build_coverage_pass_rush(db, "defense", "AAA", 2022)
    p = _cov(r)["prevent"]
    assert p["label"] == "Prevent"
    r = sq.build_coverage_pass_rush(db, "defense", "BBB", 2022)
    cv = _cov(r)
    assert cv["cover-1"]["label"] == "Cover 1" and cv["2-man"]["label"] == "2-Man"
    assert cv["combo"]["label"] == "Combo"
    assert sq._cov_key("BLOWN") == "blown" and sq._cov_label("BLOWN") == "Blown"


def test_man_zone(db):
    seed_coverage(db)
    cv = _cov(sq.build_coverage_pass_rush(db, "defense", "BBB", 2022))
    assert cv["cover-1"]["man_zone"] == "man" and cv["cover-1"]["man_dropbacks"] == 3
    assert cv["cover-3"]["man_zone"] == "zone" and cv["cover-3"]["zone_dropbacks"] == 3
    assert cv["2-man"]["man_zone"] is None  # 1 man, 1 zone tie
    assert cv["combo"]["man_zone"] is None and cv["combo"]["man_dropbacks"] == 0
    assert cv["combo"]["zone_dropbacks"] == 0  # unknown flag ignored


def test_cell_counts(db):
    seed_coverage(db)
    cv = _cov(sq.build_coverage_pass_rush(db, "defense", "BBB", 2022))
    c1 = _b(cv["cover-1"])
    assert c1["5_plus"]["sacks"] == 1 and c1["5_plus"]["attempts"] == 1
    assert c1["4"]["completions"] == 1 and c1["4"]["epa_per_dropback"] == pytest.approx(0.5)
    assert _b(cv["cover-3"])["3_or_fewer"]["interceptions"] == 1


def test_league_cells(db):
    seed_coverage(db)
    r = sq.build_coverage_pass_rush(db, "defense", "BBB", 2022)
    c1 = _cov(r)["cover-1"]
    assert sum(b["dropbacks"] or 0 for b in c1["league_buckets"]) == 4  # BBB's 3 plus AAA's play 13
    assert _b(c1, league=True)["4"]["dropbacks"] == 2
    assert "prevent" not in _cov(r)  # BBB never faced it as a defense


def test_kinds_and_unknown(db):
    seed_coverage(db)
    off = sq.build_coverage_pass_rush(db, "offense", "AAA", 2022)
    assert off["total"]["dropbacks"] == 11 and off["subject"] == {"kind": "offense", "key": "AAA"}
    qb = sq.build_coverage_pass_rush(db, "qb", "Q1", 2022, display_key="Q One")
    assert qb["total"]["dropbacks"] == 11 and qb["subject"]["key"] == "Q One"
    assert sq.build_coverage_pass_rush(db, "defense", "ZZZ", 2022) is None
    with pytest.raises(ValueError):
        sq.build_coverage_pass_rush(db, "other", "BBB", 2022)
    with pytest.raises(ValueError):
        sq.build_coverage_pass_rush(db, "defense", "BBB", 2022, scope="bad")


def test_scope_total(db):
    seed_coverage(db)
    r = sq.build_coverage_pass_rush(db, "defense", "BBB", None, scope="total")
    assert r["scope"] == "total" and r["season_range"] == {"from": 2018, "to": 2025}
    want = sum(sq.build_pass_rush(db, "defense", "BBB", s)["total"]["dropbacks"]
               for s in (2018, 2022, 2023, 2025))
    assert r["total"]["dropbacks"] == want == 18
    assert sum(c["dropbacks"] for c in r["coverages"]) + r["unlabelled_dropbacks"] == want
    assert r["source_note"] == NOTE
    assert r["coverage_seasons"] == [2025, 2023, 2022, 2018]
    assert r["seasons"] == [2025, 2023, 2022, 2018]


def test_fallback(db):
    seed_coverage(db)
    r = sq.build_coverage_pass_rush(db, "defense", "BBB", 2026)
    assert r["season"] == 2025 and r["fell_back"] is True and r["requested_season"] == 2026
    assert r["last_coverage_season"] == 2025
    n = sq.build_coverage_pass_rush(db, "defense", "BBB", None)
    assert n["season"] == 2025 and n["fell_back"] is False


def test_not_charted_season(db):
    seed_coverage(db)
    r = sq.build_coverage_pass_rush(db, "defense", "BBB", 2017)
    assert r["season"] == 2017 and r["labels_charted"] is False and r["available"] is False
    assert r["coverages"] == [] and r["fell_back"] is False


def test_source_note_by_season(db):
    seed_coverage(db)
    for s, want in ((2022, NOTE), (2023, NOTE), (2025, None)):
        assert sq.build_coverage_pass_rush(db, "defense", "BBB", s)["source_note"] == want


def _walk(o):
    if isinstance(o, dict):
        for k, v in o.items():
            yield k
            yield from _walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from _walk(v)


def test_aggregate_only_payload(db):
    seed_coverage(db)
    r = sq.build_coverage_pass_rush(db, "defense", "BBB", 2022)
    banned = {"play_id", "game_id", "nflverse_game_id", "route", "was_pressure", "n_pass_rushers"}
    assert not (set(_walk(r)) & banned)


def test_charting_matches_pass_rush_and_suppresses(db):
    seed_coverage(db)
    r = sq.build_coverage_pass_rush(db, "defense", "BBB", 2022)
    pr = sq.build_pass_rush(db, "defense", "BBB", 2022)
    assert set(r["charting"]) == set(pr["charting"])
    assert r["charting"]["hash_l"] == 6
    small = sq.build_coverage_pass_rush(db, "qb", "Q2", 2022)  # 2 matched FTN plays
    assert small["charting"]["hash_l"] is None and small["charting"]["box_n"] == 0
