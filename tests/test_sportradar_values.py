"""Pure value mapping from parsed Sportradar statistics (13-11)."""
import json
import math
from datetime import datetime
from pathlib import Path

import pytest

from src.analytics.metrics.nba_sportradar_catalog import CATALOG
from src.providers.sportradar.parse import parse_team_statistics
from src.sportradar.values import build_values

FIXTURE = Path(__file__).parent / "fixtures" / "sportradar" / "team_statistics_1.json"
NOW = datetime(2026, 11, 12, 12, 0, 0)
P1, P2, P3, P4 = (f"fixture-plyr-000{i}-0000-00000000000{i}" for i in range(1, 5))
TEAM = "fixture-team-0001-0000-000000000001"


@pytest.fixture
def row():
    return parse_team_statistics(json.loads(FIXTURE.read_text(encoding="utf-8")))


def build(row, **kw):
    args = dict(team_key="espn:14", player_keys={P1: "espn:101", P2: "espn:102", P3: "espn:103", P4: "espn:104"},
                season_year=2026, season_type="REG", job_id=7, now=NOW)
    args.update(kw)
    return build_values(row, **args)


def pick(values, metric, key):
    found = [v for v in values if v.metric_key == metric and v.entity_key == key]
    return found[0] if found else None


def test_common_fields_and_catalog_only(row):
    values, skipped = build(row)
    assert skipped == 0 and values
    for v in values:
        assert v.metric_key in CATALOG
        assert (v.source_key, v.sport, v.scope, v.period_key) == ("sportradar", "nba", "season", "2026")
        assert v.entity_type == CATALOG[v.metric_key].entity
        assert v.fetched_at == v.available_at == NOW and v.job_id == 7
        assert v.source_ref == f"seasons/2026/REG/teams/{TEAM}/statistics"
        assert "?" not in v.source_ref and "key" not in v.source_ref.lower()


def test_team_and_opponent_groups_and_samples(row):
    values, _ = build(row)
    assert pick(values, "team_off_rating", "espn:14").value_num == 114.2
    assert pick(values, "team_off_rating", "espn:14").sample_size == 20
    opp = pick(values, "team_opp_efg_pct", "espn:14")
    assert opp.value_num == 0.522 and opp.sample_size == 20
    rim = pick(values, "team_rim_fg_pct", "espn:14")
    assert rim.sample_size == 620
    assert pick(values, "team_opp_rim_fg_pct", "espn:14").sample_size == 640


def test_per_game_calc_and_missing_games(row):
    values, _ = build(row)
    assert pick(values, "team_possessions_pg", "espn:14").value_num == pytest.approx(1980.0 / 20)
    row["own"]["total"]["games_played"] = 0
    values, _ = build(row)
    assert pick(values, "team_possessions_pg", "espn:14") is None
    del row["own"]["total"]["games_played"]
    values, _ = build(row)
    assert pick(values, "team_possessions_pg", "espn:14") is None


def test_missing_usage_player_has_no_usage_value(row):
    values, _ = build(row)
    assert pick(values, "usage_pct", "espn:103") is None
    assert pick(values, "usage_pct", "espn:101").value_num == 0.281
    assert pick(values, "usage_pct", "espn:101").sample_size == 20


def test_zero_attempts_rim_player_not_written(row):
    values, _ = build(row)
    assert pick(values, "rim_fg_pct", "espn:104") is None
    assert pick(values, "rim_fg_pct", "espn:101").sample_size == 130


def test_true_zero_is_kept(row):
    values, _ = build(row)
    v = pick(values, "pts_fast_break_pg", "espn:101")
    assert v is not None and v.value_num == 0.0


def test_nonfinite_skipped(row):
    row["own"]["total"]["offensive_rating"] = math.nan
    row["own"]["total"]["defensive_rating"] = math.inf
    values, _ = build(row)
    assert pick(values, "team_off_rating", "espn:14") is None
    assert pick(values, "team_def_rating", "espn:14") is None
    assert pick(values, "team_net_rating", "espn:14") is not None


def test_unlinked_players_skipped_and_counted(row):
    values, skipped = build(row, player_keys={P1: "espn:101"})
    assert skipped == 3
    assert {v.entity_key for v in values if v.entity_type == "player"} == {"espn:101"}


def test_unlinked_team_skips_team_metrics_only(row):
    values, skipped = build(row, team_key=None)
    assert skipped == 0
    assert values and all(v.entity_type == "player" for v in values)
