"""build_player_advanced: rows, windows, statuses, cohort copy, tiles, form and takeaways."""
from datetime import datetime, timedelta

from tests._pgdb import pg_engine

import pytest
from sqlalchemy.orm import sessionmaker

from src.analytics.nfl import queries as q
from src.analytics.nfl.player_queries import build_player_advanced, tile_keys
from src.models import (
    NflverseAsset, NflverseNgs, NflversePlayer, NflversePlayerGame, NflversePlayerStat,
    ProviderHealth,
)

NOW = datetime(2026, 1, 10)
REL = datetime(2026, 1, 5, 8, 30)
D0 = datetime(2025, 9, 7)
ROW_FIELDS = {"key", "label", "group", "value", "unit", "format", "n", "n_unit", "direction", "periods",
              "peer_avg", "league_avg", "percentile", "cohort_size", "cohort_floor", "cohort_unit",
              "definition", "cohort_text", "source_text", "status", "peer_avg_pct", "league_avg_pct",
              "source_as_of", "below_floor"}


@pytest.fixture
def db():
    engine = pg_engine()

    s = sessionmaker(bind=engine, expire_on_commit=False)()
    q.clear_cohort_cache()
    yield s
    s.close()


def person(db, gsis, pos):
    db.add(NflversePlayer(gsis_id=gsis, name=f"Name {gsis}", position=pos, position_group=pos,
                          latest_team="AAA"))


def games(db, gsis, role, count, n, epa, season=2025, stype="REG"):
    for i in range(1, count + 1):
        db.add(NflversePlayerGame(
            season=season, season_type=stype, game_id=f"g{i:02d}", gsis_id=gsis, role=role, week=i,
            game_date=D0 + timedelta(days=7 * i), team="AAA", opp="BBB", n=n, sum_epa=epa * n,
            n_epa=n, sum_succ=n * 0.5, n_succ=n, sum_cpoe=n * 1.0, n_cpoe=n, sum_air=n * 8.0, n_air=n))


def assets(db):
    for ds, part in (("pbp", "2025"), ("stats", "2025"), ("ngs", "all"), ("ref", "all")):
        db.add(NflverseAsset(dataset=ds, partition=part, sha256="a", state="active",
                             activated_at=NOW - timedelta(days=3), release_updated_at=REL))
    db.add(ProviderHealth(provider="nflverse", job_type="nflverse_check",
                          last_success_at=NOW - timedelta(hours=1)))


def league(db, with_assets=True):
    for k in range(6):
        person(db, f"Q{k}", "QB")
        games(db, f"Q{k}", "dropback", 8, 20, 0.05 * k)
    person(db, "QLOW", "QB")
    games(db, "QLOW", "dropback", 3, 10, 0.5)
    for k in range(3):
        person(db, f"W{k}", "WR")
        games(db, f"W{k}", "target", 6, 10, 0.1 * k)  # W0 has a true zero EPA
        db.add(NflversePlayerStat(season=2025, season_type="REG", week=0, gsis_id=f"W{k}", targets=60.0,
                                  target_share=0.1 * k, air_yards_share=0.2, wopr=0.3 * k))
    person(db, "R0", "RB")
    games(db, "R0", "target", 6, 10, 0.4)
    games(db, "R0", "rush", 6, 10, 0.1)
    db.add(NflversePlayerStat(season=2025, season_type="REG", week=0, gsis_id="R0", targets=60.0,
                              target_share=0.15, air_yards_share=0.1, wopr=0.5))
    db.add(NflverseNgs(family="receiving", season=2025, season_type="REG", week=0, gsis_id="W1",
                       targets=60.0, avg_separation=3.1, avg_yac_above_expectation=0.4, receptions=40.0))
    if with_assets:
        assets(db)
    db.commit()


def rows(payload):
    return {r["key"]: r for g in payload["groups"] for r in g["rows"]}


def adv(db, gsis, window="season", st="REG", season=2025, **kw):
    return build_player_advanced(db, gsis, season, st, window, now=NOW, **kw)


def test_qb_rows_and_fields(db):
    league(db)
    p = adv(db, "Q3")
    assert [g["key"] for g in p["groups"]][:2] == ["efficiency", "passing"]
    r = rows(p)
    assert set(r["epa_per_dropback"]) >= ROW_FIELDS
    assert set(r) >= {"epa_per_dropback", "success_rate_dropback", "cpoe", "adot"}
    e = r["epa_per_dropback"]
    assert e["value"] == pytest.approx(0.15) and e["n"] == 160 and e["percentile"] == 58
    assert e["cohort_size"] == 6 and e["cohort_floor"] == 100 and e["n_unit"] == "dropbacks"
    assert e["cohort_text"] == "vs 6 QBs with 100+ dropbacks" and e["status"] == "usable"


def test_season_only_removed_and_empty(db):
    league(db)
    p = adv(db, "W1", window="l5")
    assert p["season_only_note"] is True
    assert not set(rows(p)) & {"target_share", "wopr", "air_yards_share", "ngs_separation"}
    assert adv(db, "W1")["season_only_note"] is False
    nodata = adv(db, "Q0", season=2024)
    assert nodata["has_usable_group"] is False
    assert all(r["status"] == "missing" for r in rows(nodata).values())


def test_published_and_ngs_by_season_type(db):
    league(db)
    reg = rows(adv(db, "W1"))
    assert reg["target_share"]["value"] == pytest.approx(0.1) and reg["target_share"]["status"] == "usable"
    assert reg["ngs_separation"]["value"] == pytest.approx(3.1) and reg["ngs_separation"]["status"] == "usable"
    assert rows(adv(db, "W0"))["ngs_separation"]["status"] == "missing"  # unqualified
    both = rows(adv(db, "W1", st="BOTH"))
    assert both["target_share"]["status"] == "missing" and both["target_share"]["value"] is None
    assert both["ngs_separation"]["status"] == "missing"
    post = rows(adv(db, "W1", st="POST"))
    assert post["target_share"]["value"] is None and post["ngs_separation"]["status"] == "missing"


def test_ryoe_before_2018_and_true_zero(db):
    league(db)
    old = rows(adv(db, "R0", season=2017))
    assert old["ngs_ryoe_per_att"]["status"] == "missing"
    zero = rows(adv(db, "W0"))["epa_per_target"]
    assert zero["value"] == 0.0 and zero["value"] is not None and zero["status"] == "usable"


def test_below_floor_subject(db):
    league(db)
    r = rows(adv(db, "QLOW"))["epa_per_dropback"]
    assert r["value"] == pytest.approx(0.5) and r["n"] == 30
    assert r["percentile"] is None and r["below_floor"] is True
    assert r["cohort_text"] == "Below 100 dropbacks for a percentile"
    assert r["peer_avg"] is not None


def test_no_other_peers(db):
    person(db, "Q0", "QB")
    games(db, "Q0", "dropback", 8, 20, 0.1)
    assets(db)
    db.commit()
    r = rows(adv(db, "Q0", window="l5"))["epa_per_dropback"]
    assert r["percentile"] is None and r["cohort_text"] == "No other QBs meet 20+ dropbacks yet."


def test_tile_keys(db):
    league(db)
    assert adv(db, "Q3")["tile_keys"] == ["epa_per_dropback", "cpoe", "success_rate_dropback", "adot"]
    assert adv(db, "Q3", pinned_keys=("adot",))["tile_keys"][0] == "adot"
    assert len(adv(db, "Q3", pinned_keys=("adot",))["tile_keys"]) == 4
    short = adv(db, "W1", window="l5")["tile_keys"]
    assert short == ["epa_per_target", "success_rate_target"]  # never padded
    assert tile_keys("QB", [], ()) == []


def test_windows_form_and_takeaways(db):
    league(db)
    p = adv(db, "Q3", window="l5")
    assert p["games_completed"] == 8
    assert [w["id"] for w in p["windows"]] == ["l5", "l10", "season"]
    assert p["windows"][0]["selected"] is True and p["windows"][1]["text"] == "Last 8 games"
    pts = p["form"]["points"]
    assert len(pts) == 8 and sum(1 for x in pts if x["in_window"]) == 5
    assert set(pts[0]) >= {"date", "opp_abbr", "value", "n"}
    assert set(p["form"]["league_band"]) == {"p25", "p75", "mean"}
    assert isinstance(p["takeaways"]["t1"], str) and isinstance(p["takeaways"]["t3"], str)
    assert "Last 5 games" in p["takeaways"]["t3"]
    assert adv(db, "Q3")["takeaways"]["t3"] is None


def test_no_usable_group_hides(db):
    league(db, with_assets=False)
    p = adv(db, "Q3")
    assert p["has_usable_group"] is False
    assert all(r["status"] != "usable" for r in rows(p).values())


def test_peer_and_league_percent_positions(db):
    league(db)
    w = rows(adv(db, "W1"))["epa_per_target"]
    assert w["peer_avg"] is not None and w["league_avg"] is not None
    assert isinstance(w["peer_avg_pct"], int) and isinstance(w["league_avg_pct"], int)
    qb = rows(adv(db, "Q3"))["epa_per_dropback"]
    assert qb["league_avg"] is None and qb["league_avg_pct"] is None
    assert qb["peer_avg_pct"] == 50 or isinstance(qb["peer_avg_pct"], int)


def test_source_as_of(db):
    league(db)
    p = adv(db, "Q3")
    assert all(r["source_as_of"] == REL.isoformat() for r in rows(p).values() if r["group"] != "ngs")
    assert p["attribution"] == {"nflverse": True, "ngs": False, "ftn": False,
                                "source_as_of": REL.isoformat()}
