"""Availability features from player_status_snapshots (15.1-14): cutoff, unknown stays unknown, no roster rebuild."""
from datetime import timedelta

import pandas as pd
import pytest
from sqlalchemy import select, text

from src.lab.pregame.build import build_pregame_features
from src.lab.pregame.catalog import CATALOG, features_for
from src.models import Player, PlayerStatusSnapshot
from tests.lab._league import kickoff_for, seed_league

G = "2024_02_CCC_AAA"  # home AAA, away CCC
KEYS = ["avail_out_diff", "avail_dq_diff", "avail_qb_out_diff"]
_SEQ = {"n": 0}


def target(db):
    ns = seed_league(db)
    kickoff = kickoff_for(2024, 2)
    return ns.espn[G], kickoff, kickoff - timedelta(minutes=60)


def add_player(db, team="AAA", position="WR"):
    _SEQ["n"] += 1
    p = Player(espn_id=f"9{_SEQ['n']:04d}", sport="nfl", name=f"P{_SEQ['n']}", current_team_abbr=team,
               position_abbr=position)
    db.add(p)
    db.flush()
    return p.id


def snap(db, espn, player_id, at, *, team="AAA", position="WR", injury=None, roster="active", label=None):
    _SEQ["n"] += 1
    db.add(PlayerStatusSnapshot(
        snapshot_at=at, label=label or f"L{_SEQ['n']}", game_id=espn, player_id=player_id,
        injury_status=injury, roster_status=roster, team_abbr=team, position_abbr=position))
    db.flush()


def build(db, keys=KEYS):
    db.commit()
    return build_pregame_features(db, game_ids=[G], feature_keys=keys)


def test_catalog_has_the_three_availability_features_in_the_performance_variant():
    for key in KEYS:
        d = CATALOG[key]
        assert d.sport == "nfl" and not d.uses_market and d.min_season is None
        assert "strictly before" in d.available_rule
        assert key in features_for("nfl", "performance")


def test_out_diff_is_home_minus_away_with_provenance_before_as_of(lab_db):
    espn, kickoff, as_of = target(lab_db)
    home, away = add_player(lab_db, "AAA"), add_player(lab_db, "CCC")
    early, late = as_of - timedelta(hours=21), as_of - timedelta(hours=1)
    snap(lab_db, espn, home, early, team="AAA", injury="Out")
    snap(lab_db, espn, away, late, team="CCC", injury=None)
    features, prov = build(lab_db, ["avail_out_diff"])
    assert features.loc[G, "avail_out_diff"] == 1.0
    assert prov.loc[G, "avail_out_diff"] == pd.Timestamp(late)
    assert prov.loc[G, "avail_out_diff"] < pd.Timestamp(as_of)


def test_no_snapshot_rows_is_nan_not_zero(lab_db):
    target(lab_db)
    features, prov = build(lab_db)
    assert features.loc[G, KEYS].isna().all() and prov.loc[G, KEYS].isna().all()


def test_dq_and_qb_features_and_no_double_counting(lab_db):
    espn, _, as_of = target(lab_db)
    at = as_of - timedelta(hours=3)
    for status in ("Questionable", "Doubtful"):
        snap(lab_db, espn, add_player(lab_db), at, team="AAA", injury=status)
    snap(lab_db, espn, add_player(lab_db), at, team="CCC", injury="Questionable")
    snap(lab_db, espn, add_player(lab_db), at, team="CCC", injury="Out", position="QB")
    snap(lab_db, espn, add_player(lab_db), at, team="CCC", injury="Doubtful", position="QB")
    snap(lab_db, espn, add_player(lab_db), at, team="AAA", injury="Questionable", position="QB")  # not out/doubtful
    features, _ = build(lab_db)
    row = features.loc[G]
    assert row["avail_dq_diff"] == (3 - 2)    # home: Q, D, Q(QB); away: Q, D(QB)
    assert row["avail_out_diff"] == -1.0       # away QB out
    assert row["avail_qb_out_diff"] == -1.0    # two away QBs count once


def test_ir_roster_status_counts_as_out(lab_db):
    espn, _, as_of = target(lab_db)
    snap(lab_db, espn, add_player(lab_db), as_of - timedelta(hours=2), team="AAA", injury=None, roster="IR")
    features, _ = build(lab_db, ["avail_out_diff"])
    assert features.loc[G, "avail_out_diff"] == 1.0


def test_snapshot_at_exactly_as_of_is_rejected(lab_db):
    espn, _, as_of = target(lab_db)
    snap(lab_db, espn, add_player(lab_db), as_of, team="AAA", injury="Out")
    features, prov = build(lab_db)
    assert features.loc[G, KEYS].isna().all() and prov.loc[G, KEYS].isna().all()


def test_post_cutoff_snapshot_is_rejected(lab_db):
    espn, _, as_of = target(lab_db)
    snap(lab_db, espn, add_player(lab_db), as_of + timedelta(minutes=5), team="AAA", injury="Out")
    features, _ = build(lab_db)
    assert features.loc[G, KEYS].isna().all()  # late only: unknown, not 0


def test_latest_snapshot_strictly_before_as_of_wins(lab_db):
    espn, _, as_of = target(lab_db)
    pid = add_player(lab_db)
    snap(lab_db, espn, pid, as_of - timedelta(hours=23), injury="Out", label="T-24h")
    snap(lab_db, espn, pid, as_of - timedelta(hours=2), injury=None, label="T-3h")
    snap(lab_db, espn, pid, as_of, injury="Out", label="T-1h")  # at the cutoff: ignored
    features, _ = build(lab_db, ["avail_out_diff"])
    assert features.loc[G, "avail_out_diff"] == 0.0  # the T-3h row says healthy


def test_null_team_rows_are_unknown(lab_db):
    espn, _, as_of = target(lab_db)
    snap(lab_db, espn, add_player(lab_db), as_of - timedelta(hours=2), team=None, injury="Out")
    features, _ = build(lab_db)
    assert features.loc[G, KEYS].isna().all()


def test_player_on_neither_team_is_ignored(lab_db):
    espn, _, as_of = target(lab_db)
    snap(lab_db, espn, add_player(lab_db), as_of - timedelta(hours=2), team="ZZZ", injury="Out")
    features, _ = build(lab_db)
    assert features.loc[G, KEYS].isna().all()


def test_later_roster_change_does_not_move_the_value(lab_db):
    espn, _, as_of = target(lab_db)
    pid = add_player(lab_db, "AAA")
    snap(lab_db, espn, pid, as_of - timedelta(hours=2), team="AAA", injury="Out")
    before, _ = build(lab_db)
    lab_db.execute(text("UPDATE players SET current_team_abbr = 'CCC', position_abbr = 'QB' WHERE id = :i"), {"i": pid})
    lab_db.commit()
    after, _ = build(lab_db)
    pd.testing.assert_frame_equal(before, after)
    assert before.loc[G, "avail_out_diff"] == 1.0


def test_two_snapshots_at_the_same_instant_resolve_to_the_later_row_by_id(lab_db):
    """ENG-WR-08: the id tie-break is live, so a same-instant pair always resolves to the last-written row."""
    from src.lab.pregame.build import _SNAPSHOT_COLUMNS
    from src.lab.pregame.nfl import availability_family
    espn, kickoff, as_of = target(lab_db)
    home = add_player(lab_db, "AAA")
    at = as_of - timedelta(hours=3)
    snap(lab_db, espn, home, at, team="AAA", injury="Out")
    snap(lab_db, espn, home, at, team="AAA", injury=None)       # same instant, written later: the one that counts
    features, _ = build(lab_db, ["avail_out_diff"])
    assert features.loc[G, "avail_out_diff"] == 0
    assert "snapshot_id" in _SNAPSHOT_COLUMNS
    rows = lab_db.execute(text("SELECT game_id, player_id, snapshot_at, injury_status, roster_status, team_abbr, "
                               "position_abbr, id FROM player_status_snapshots ORDER BY id")).fetchall()
    snaps = pd.DataFrame([tuple(r) for r in rows], columns=_SNAPSHOT_COLUMNS)
    targets = pd.DataFrame({"espn": [espn], "as_of": [pd.Timestamp(as_of)], "home_team": ["AAA"],
                            "away_team": ["CCC"]}, index=pd.Index([G], name="game_id"))
    forward, _ = availability_family(targets, snaps)
    backward, _ = availability_family(targets, snaps.iloc[::-1].reset_index(drop=True))
    assert forward.loc[G, "avail_out_diff"] == backward.loc[G, "avail_out_diff"] == 0
