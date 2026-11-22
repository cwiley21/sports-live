"""build_player_advanced on the throwaway Postgres database (Phase 14, NBAA-02).

The league: eight guards with 600 minutes (ids 201-208, skill 0-7), two guards below the 500-minute
floor (209, 210), one forward (301) and one center (401). Skill raises points and turnovers, so the
best true-shooting guard (208) is also the worst turnover guard. Nothing here commits.
"""
import json
from datetime import datetime, timedelta

import pytest

from src.models import Player
from src.nba_analytics import derive
from src.nba_analytics.read_common import mid_rank_percentile
from src.nba_analytics.read_player import build_player_advanced
from tests.test_nba_read_windows import NOW, SEASON, add_game, add_player, add_team_game, put_value

DAY0 = datetime(2025, 11, 1)
SUBJECT = "205"
TEAM_A, TEAM_B = "1610612738", "1610612748"  # NBA.com ids: BOS and MIA
STINT_A = f"{SEASON}:T{TEAM_A}"  # on/off is stored per team stint
STINT_B = f"{SEASON}:T{TEAM_B}"
LATE_BONUS = 12  # the subject scores 12 more points a game over games 16-20


def seed_league(db, subject_bonus=True):
    ids = {}
    skills = {str(200 + i + 1): i for i in range(8)}  # 201..208 -> 0..7
    layout = [(e, s, "PG" if s % 2 == 0 else "SG", 20, 30.0) for e, s in skills.items()]
    layout += [("209", 1, "SG", 8, 25.0), ("210", 6, "G", 8, 25.0),  # below the 500-minute floor
               ("301", 3, "SF", 20, 30.0), ("401", 4, "C", 20, 30.0)]
    for espn, skill, pos, games, minutes in layout:
        player = add_player(db, espn, position=pos)
        ids[espn] = player
        for g in range(1, games + 1):
            bonus = LATE_BONUS if (espn == SUBJECT and subject_bonus and g >= 16) else 0
            add_game(db, player, g, date=DAY0 + timedelta(days=g), minutes=minutes,
                     pts=14 + 2 * skill + bonus, tov=1 + skill, ast=3 + skill)
    for g in range(1, 21):
        add_team_game(db, "1", g, date=DAY0 + timedelta(days=g), opp="2" if g % 2 else "3")
    db.flush()
    return ids


def rows_of(payload, group="efficiency"):
    block = next(g for g in payload["groups"] if g["key"] == group)
    return {r["key"]: r for r in block["rows"]}


def expected_ts(skill, games=20, bonus_games=0):
    pts = games * (14 + 2 * skill) + bonus_games * LATE_BONUS
    return derive.ts_pct(pts, 14 * games, 5 * games)


def build(db, espn=SUBJECT, season=SEASON, st="REG", window="season", pinned=()):
    return build_player_advanced(db, espn, season, st, window, pinned, now=NOW)


# ------------------------------------------------------------------ derived-only Season view (SC2)

def test_season_efficiency_group_from_derived_only(pg_session):
    db = pg_session
    seed_league(db)
    out = build(db)
    assert out["has_usable_group"] and out["season"] == SEASON and out["season_label"] == "2025-26"
    assert out["games_completed"] == 20 and out["season_only_groups"] == []
    assert [g["key"] for g in out["groups"]] == ["efficiency"]  # no stats.nba.com data, no on/off
    rows = rows_of(out)
    assert list(rows) == ["ts_pct", "efg_pct", "usage_pct", "ast_rate", "tov_rate"]

    ts = rows["ts_pct"]
    assert ts["source"] == "derived" and ts["calc_version"] == derive.CALC_VERSION
    assert ts["value"] == pytest.approx(expected_ts(4, bonus_games=5))
    assert ts["n"] == 600 and ts["n_unit"] == "minutes" and ts["unit"] == "pct" and ts["format"] == "rate"
    assert ts["direction"] == "higher_better" and ts["periods"] == ["season", "l10", "l5"]
    assert ts["cohort_floor"] == 500 and ts["cohort_size"] == 8 and ts["cohort_unit"] == "guards"
    assert ts["cohort_text"] == "vs 8 guards with 500+ minutes"
    assert ts["source_text"] == f"Source: our calculation (v{derive.CALC_VERSION}) from ESPN box scores."
    assert ts["definition"] and ts["status"] == "usable" and not ts["below_floor"]

    guard_values = [expected_ts(s, bonus_games=5 if s == 4 else 0) for s in range(8)]
    assert ts["peer_avg"] == pytest.approx(sum(guard_values) / 8)
    league = guard_values + [expected_ts(3), expected_ts(4)]  # plus the forward and the center
    assert ts["league_avg"] == pytest.approx(sum(league) / len(league))
    assert ts["percentile"] == mid_rank_percentile(ts["value"], guard_values, True)
    assert ts["league_distribution"]["min"] == pytest.approx(min(league))
    assert ts["league_distribution"]["max"] == pytest.approx(max(league))
    # the whole payload is plain JSON (no datetimes)
    json.dumps(out)


def test_tov_rate_percentile_is_inverted(pg_session):
    db = pg_session
    seed_league(db)
    best_shooter = rows_of(build(db, "208"))
    assert best_shooter["ts_pct"]["percentile"] == 94  # 100 * (7 + 0.5) / 8
    tov = best_shooter["tov_rate"]
    assert tov["direction"] == "lower_better"
    assert tov["percentile"] == 6  # the most turnovers of eight guards: low is the bad end
    cleanest = rows_of(build(db, "201"))["tov_rate"]
    assert cleanest["percentile"] == 94  # fewest turnovers reads as high, so higher is always better
    # usage is descriptive: ordered like higher-is-better and flagged so the UI draws no good/bad cue
    assert rows_of(build(db, "208"))["usage_pct"]["direction"] == "descriptive"


def test_below_floor_subject_keeps_value_but_no_percentile(pg_session):
    db = pg_session
    seed_league(db)
    row = rows_of(build(db, "209"))["ts_pct"]
    assert row["value"] == pytest.approx(expected_ts(1, games=8)) and row["n"] == 200
    assert row["percentile"] is None and row["below_floor"] is True
    assert row["cohort_text"] == "Below 500 minutes for a percentile"
    assert row["cohort_size"] == 8 and row["peer_avg"] is not None  # the reference chip still renders


def test_lone_qualifier_has_no_cohort_text_peers(pg_session):
    db = pg_session
    seed_league(db)
    row = rows_of(build(db, "301"))["ts_pct"]  # the only qualifying forward
    assert row["cohort_text"] == "No other forwards meet 500+ minutes yet."
    assert row["percentile"] is None and row["peer_avg"] is None and row["league_avg"] is not None


# ------------------------------------------------------------------ same-source rule

def test_same_source_fallback_and_nba_stats_cohort(pg_session):
    db = pg_session
    seed_league(db)
    # the subject has stats.nba.com values, but only ONE qualifying guard peer, and one peer is below the floor
    put_value(db, "ts_pct", "nba_stats", "205", 0.55, 600)
    put_value(db, "ts_pct", "nba_stats", "204", 0.50, 600)
    put_value(db, "ts_pct", "nba_stats", "209", 0.70, 200)
    ts = rows_of(build(db))["ts_pct"]
    assert ts["source"] == "derived" and ts["value"] == pytest.approx(expected_ts(4, bonus_games=5))
    assert ts["peer_avg"] == pytest.approx(sum(expected_ts(s, bonus_games=5 if s == 4 else 0) for s in range(8)) / 8)

    # a second qualifying peer makes a same-source reference: now the whole row is stats.nba.com
    put_value(db, "ts_pct", "nba_stats", "206", 0.58, 600)
    put_value(db, "ts_pct", "nba_stats", "301", 0.52, 600)  # forward: league only, never the guard cohort
    out = build(db)
    ts = rows_of(out)["ts_pct"]
    assert ts["source"] == "nba_stats" and ts["calc_version"] is None and ts["value"] == 0.55
    assert ts["source_text"] == "Source: stats.nba.com" and ts["n"] == 600
    assert ts["cohort_size"] == 3 and ts["cohort_text"] == "vs 3 guards with 500+ minutes"
    assert ts["peer_avg"] == pytest.approx((0.50 + 0.55 + 0.58) / 3)
    assert ts["league_avg"] == pytest.approx((0.50 + 0.55 + 0.58 + 0.52) / 4)
    assert ts["percentile"] == 50
    # the other metrics have no stats.nba.com values, so they stay on our calculation
    assert rows_of(out)["efg_pct"]["source"] == "derived"
    assert out["attribution"]["nba_stats"] is True
    assert out["attribution"]["derived_calc_version"] == derive.CALC_VERSION


def test_stale_nba_stats_falls_back_to_derived(pg_session):
    db = pg_session
    seed_league(db)
    old = NOW - timedelta(days=30)  # the nba_stats binding goes stale after 10 days
    for espn, value in (("205", 0.55), ("204", 0.50), ("206", 0.58)):
        put_value(db, "ts_pct", "nba_stats", espn, value, 600, fetched_at=old)
    ts = rows_of(build(db))["ts_pct"]
    assert ts["source"] == "derived"


def test_both_season_types_never_use_nba_stats(pg_session):
    db = pg_session
    seed_league(db)
    for espn, value in (("205", 0.55), ("204", 0.50), ("206", 0.58)):
        put_value(db, "ts_pct", "nba_stats", espn, value, 600)
    assert rows_of(build(db))["ts_pct"]["source"] == "nba_stats"
    assert rows_of(build(db, st="BOTH"))["ts_pct"]["source"] == "derived"  # stored values cannot pool types


# ------------------------------------------------------------------ windows

def test_l5_and_l10_are_derived_pools_without_onoff(pg_session):
    db = pg_session
    seed_league(db)
    for espn, value in (("205", 0.55), ("204", 0.50), ("206", 0.58)):
        put_value(db, "ts_pct", "nba_stats", espn, value, 600)
    for metric, v in (("onoff_on", 4.0), ("onoff_off", -1.0), ("onoff_diff", 5.0)):
        put_value(db, metric, "nba_stats", SUBJECT, v, 600, period=STINT_A)
    assert [g["key"] for g in build(db)["groups"]] == ["efficiency", "onoff"]

    out = build(db, window="l5")
    assert [g["key"] for g in out["groups"]] == ["efficiency"]  # on/off is season-only
    assert out["season_only_groups"] == ["onoff", "lineups", "shots"]
    ts = rows_of(out)["ts_pct"]
    assert ts["source"] == "derived" and ts["value"] == pytest.approx(derive.ts_pct(5 * (22 + 12), 70, 25))
    assert ts["n"] == 150 and ts["cohort_floor"] == 100
    # the two low-minute guards played 125 minutes in their last five games, so they meet the L5 floor
    assert ts["cohort_size"] == 10 and ts["cohort_text"] == "vs 10 guards with 100+ minutes"
    assert [w["id"] for w in out["windows"]] == ["l5", "l10", "season"] and out["windows"][0]["selected"]

    out10 = build(db, window="l10")
    ts10 = rows_of(out10)["ts_pct"]
    assert ts10["n"] == 300 and ts10["cohort_floor"] == 200 and ts10["cohort_size"] == 10  # 200 minutes: at the floor
    assert ts10["value"] == pytest.approx(derive.ts_pct(5 * 22 + 5 * 34, 140, 50))
    assert out10["season_only_groups"] == ["onoff", "lineups", "shots"]


def test_window_labels_use_real_game_counts_and_skip_zero_minute_games(pg_session):
    db = pg_session
    seed_league(db)
    short = add_player(db, "250")
    for g in range(1, 4):
        add_game(db, short, g, date=DAY0 + timedelta(days=g), minutes=20.0, pts=10)
    add_game(db, short, 4, date=DAY0 + timedelta(days=30), minutes=0.0, pts=99)  # DNP row never counts
    out = build(db, "250", window="l5")
    assert out["games_completed"] == 3
    assert [(w["id"], w["text"]) for w in out["windows"]] == [("l5", "Last 3 games"), ("season", "Season")]
    row = rows_of(out)["ts_pct"]
    assert row["n"] == 60 and row["value"] == pytest.approx(derive.ts_pct(30, 42, 15))


def test_postseason_and_both_pool_the_right_types(pg_session):
    db = pg_session
    ids = seed_league(db)
    for g in range(101, 104):
        add_game(db, ids[SUBJECT], g, date=DAY0 + timedelta(days=200 + g), minutes=30.0, season_type=3)
    assert build(db, st="REG")["games_completed"] == 20
    assert build(db, st="POST")["games_completed"] == 3
    assert build(db, st="BOTH")["games_completed"] == 23
    post = rows_of(build(db, st="POST"))["ts_pct"]
    assert post["n"] == 90 and post["percentile"] is None  # 90 minutes: below the 500 floor


# ------------------------------------------------------------------ on/off

def test_onoff_group_is_season_only_nba_stats_without_peers(pg_session):
    db = pg_session
    seed_league(db)
    put_value(db, "onoff_on", "nba_stats", SUBJECT, 4.5, 1300, period=STINT_A)
    put_value(db, "onoff_off", "nba_stats", SUBJECT, -2.0, 1300, period=STINT_A)
    put_value(db, "onoff_diff", "nba_stats", SUBJECT, 6.5, 1300, period=STINT_A)
    out = build(db)
    assert [g["key"] for g in out["groups"]] == ["efficiency", "onoff"]
    rows = rows_of(out, "onoff")
    assert list(rows) == ["onoff_on", "onoff_off", "onoff_diff"]
    diff = rows["onoff_diff"]
    assert diff["value"] == 6.5 and diff["n"] == 1300 and diff["n_unit"] == "minutes"
    assert diff["source"] == "nba_stats" and diff["source_text"] == "Source: stats.nba.com"
    assert diff["percentile"] is None and diff["peer_avg"] is None and diff["league_avg"] is None
    assert diff["periods"] == ["season"] and diff["status"] == "usable"
    # BOTH has no stored on/off (cannot pool)
    assert [g["key"] for g in build(db, st="BOTH")["groups"]] == ["efficiency"]


def test_traded_player_onoff_shows_the_main_stint_and_never_mixes_teams(pg_session):
    """CR-01: two team stints are two series; the reader shows the one with the most on-court minutes."""
    db = pg_session
    seed_league(db)
    for metric, a, b in (("onoff_on", 4.5, -3.0), ("onoff_off", -2.0, 1.0), ("onoff_diff", 6.5, -4.0)):
        put_value(db, metric, "nba_stats", SUBJECT, a, 1300, period=STINT_A)
        put_value(db, metric, "nba_stats", SUBJECT, b, 300, period=STINT_B)
    rows = rows_of(build(db), "onoff")
    assert [rows[k]["value"] for k in ("onoff_on", "onoff_off", "onoff_diff")] == [4.5, -2.0, 6.5]
    assert {r["n"] for r in rows.values()} == {1300}
    # a different season's stint is never picked up
    assert "onoff" not in [g["key"] for g in build(db, season=SEASON - 1)["groups"]]
    # the same minutes on both teams: the lower period key wins, deterministically
    for metric in ("onoff_on", "onoff_off", "onoff_diff"):
        put_value(db, metric, "nba_stats", SUBJECT, 9.0, 1300, period=STINT_B)
    assert rows_of(build(db), "onoff")["onoff_on"]["value"] == 4.5  # TEAM_A id sorts before TEAM_B


# ------------------------------------------------------------------ form and tiles

def test_form_series_is_derived_per_game_true_shooting(pg_session):
    db = pg_session
    seed_league(db)
    out = build(db, window="l5")
    form = out["form"]
    assert form["key"] == "ts_pct" and form["source"] == "derived"
    pts = form["points"]
    assert len(pts) == 20 and [p["in_window"] for p in pts] == [False] * 15 + [True] * 5
    assert pts[0]["value"] == pytest.approx(derive.ts_pct(22, 14, 5)) and pts[0]["n"] == 30
    assert pts[-1]["value"] == pytest.approx(derive.ts_pct(34, 14, 5))
    assert pts[0]["opp_abbr"] == "BOS" and pts[1]["opp_abbr"] == "NO"  # opponents 2 and 3 (ESPN abbreviations)
    assert pts[0]["date"] < pts[-1]["date"]
    assert all(p["in_window"] for p in build(db)["form"]["points"])  # Season: every game is in the window


def test_form_is_empty_with_fewer_than_two_games(pg_session):
    db = pg_session
    seed_league(db)
    one = add_player(db, "260")
    add_game(db, one, 1, date=DAY0 + timedelta(days=1), minutes=20.0)
    assert build(db, "260")["form"]["points"] == []


def test_tile_keys_default_pinned_and_reference_required(pg_session):
    db = pg_session
    seed_league(db)
    assert build(db)["tile_keys"] == ["ts_pct", "usage_pct", "efg_pct", "tov_rate"]
    pinned = build(db, pinned=["ast_rate", "bogus", "ts_pct", "ast_rate"])
    assert pinned["tile_keys"] == ["ast_rate", "ts_pct", "usage_pct", "efg_pct"]  # pinned first, max four
    assert pinned["pinned_keys"] == ["ast_rate", "ts_pct"]  # unknown keys are dropped


def test_no_reference_means_no_tiles(pg_session):
    db = pg_session
    only = add_player(db, "270")
    for g in range(1, 21):
        add_game(db, only, g, date=DAY0 + timedelta(days=g), minutes=30.0)
    out = build(db, "270")
    assert out["has_usable_group"]  # the values are real ...
    row = rows_of(out)["ts_pct"]
    assert row["peer_avg"] is None and row["league_avg"] is None and row["percentile"] is None
    assert out["tile_keys"] == []  # ... but a tile needs a same-source reference


# ------------------------------------------------------------------ guard, unknowns, validation

def test_source_guard_payload_has_no_sportradar(pg_session):
    db = pg_session
    seed_league(db)
    for espn in ("205", "204", "206"):
        put_value(db, "ts_pct", "nba_stats", espn, 0.55, 600)
        put_value(db, "ts_pct", "sportradar", espn, 0.9876, 600)  # restricted trial data
    out = build(db)  # there is no viewer argument: every viewer, analyst included, gets this payload
    text = json.dumps(out)
    assert "sportradar" not in text and "0.9876" not in text
    for group in out["groups"]:
        assert {r["source"] for r in group["rows"]} <= {"nba_stats", "derived"}


def test_unknown_and_non_nba_players_return_none(pg_session):
    db = pg_session
    seed_league(db)
    assert build(db, "99999") is None
    db.add(Player(espn_id="555", sport="nfl", name="Not Basketball", position_abbr="QB"))
    db.flush()
    assert build(db, "555") is None


def test_player_with_no_games_has_no_usable_group(pg_session):
    db = pg_session
    seed_league(db)
    add_player(db, "280")
    out = build_player_advanced(db, "280", None, "REG", "season", (), now=NOW)
    assert out["groups"] == [] and out["has_usable_group"] is False and out["tile_keys"] == []
    assert out["season"] is None and out["seasons"] == [] and out["windows"] == [] and out["form"] is None
    # a season in which the player did not play
    other = build(db, SUBJECT, season=2024)
    assert other["groups"] == [] and other["has_usable_group"] is False and other["games_completed"] == 0
    assert other["attribution"] == {"nba_stats": False, "derived_calc_version": None, "source_as_of": None}


def test_defaults_and_envelope_fields(pg_session):
    db = pg_session
    seed_league(db)
    out = build_player_advanced(db, SUBJECT, None, "reg", "SEASON", now=NOW)  # case-insensitive, default season
    assert out["season"] == SEASON and out["seasons"] == [SEASON]
    assert out["player"]["position_group"] == "guards" and out["player"]["team"]["abbr"] == "ATL"
    assert out["shots"] is None and out["lineups"] == []
    assert out["takeaways"] == {"t1": None, "t3": None, "ts1": None}
    assert out["attribution"]["nba_stats"] is False
    assert out["attribution"]["source_as_of"] == (DAY0 + timedelta(days=20)).isoformat()


@pytest.mark.parametrize("kwargs", [
    {"window": "l7"}, {"st": "SUMMER"}, {"season": 1999}, {"season": "abc"}, {"season": 2999}, {"season": True},
])
def test_bad_parameters_raise(pg_session, kwargs):
    db = pg_session
    seed_league(db)
    with pytest.raises(ValueError):
        build(db, **kwargs)
