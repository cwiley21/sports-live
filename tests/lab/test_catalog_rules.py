"""Static rules for the pre-game feature catalog (R-07, D-09, R-08): no leaky source can be registered."""
import re
from pathlib import Path

import pytest

import src.nba_analytics.models  # noqa: F401  (registers the nba_team_game table)

from src.lab.pregame.catalog import BENCHMARK_ONLY_SOURCES, CATALOG, FeatureDef, features_for
from src.models import Base

FTN_RE = re.compile(r"n_blitzers|nflverse_ftn_plays|NflverseFtnPlay")
SRC_LAB = Path(__file__).resolve().parents[2] / "src" / "lab"


NFL = {k: d for k, d in CATALOG.items() if d.sport == "nfl"}
NBA = {k: d for k, d in CATALOG.items() if d.sport == "nba"}


def test_catalog_has_the_agreed_features_plus_availability():
    from src.lab.pregame import nfl
    base = {
        "elo_diff", "matchup_margin_pred", "matchup_pass_epa_diff", "matchup_rush_epa_diff",
        "roll_off_epa_l5_diff", "roll_def_epa_l5_diff",
        "rest_diff", "div_game", "travel_miles_away", "tz_shift_away_hours",
        "home_streak_home", "away_streak_road",
        "wx_temp_f", "wx_wind_mph", "wx_precip_prob", "wx_indoor",
        "opening_home_no_vig",
        "avail_out_diff", "avail_dq_diff", "avail_qb_out_diff",
    }
    expected = base | {"points_total_pred", "rest_sum"} | set(nfl.ROLLING_KEYS)
    assert base <= set(NFL)
    assert set(NFL) == expected


def test_every_entry_is_complete_and_snake_case():
    for key, d in CATALOG.items():
        assert isinstance(d, FeatureDef) and d.key == key
        assert re.fullmatch(r"[a-z][a-z0-9_]*", key), key
        assert d.sources and all(re.fullmatch(r"[a-z_]+\.[a-z_0-9]+", s) for s in d.sources), key
        assert d.available_rule.strip(), key
        assert d.sport in ("nfl", "nba") and d.label.strip()


def test_no_closing_line_features():
    for key, d in CATALOG.items():
        leaked = set(d.sources) & BENCHMARK_ONLY_SOURCES
        assert not leaked, f"{key} reads benchmark-only sources {leaked}"
        # current odds are overwritten on refresh, so they have no "as of": only the history table is allowed
        assert not any(s.startswith("game_odds.") for s in d.sources), key


def test_benchmark_list_covers_the_closing_and_result_columns():
    required = {"spread_line", "home_spread", "total_line", "home_moneyline", "away_moneyline", "temp", "wind",
                "result", "total", "home_qb_id", "away_qb_id", "home_qb_name", "away_qb_name"}
    assert {f"nflverse_games.{c}" for c in required} <= BENCHMARK_ONLY_SOURCES
    assert any(s.startswith("game_odds.") for s in BENCHMARK_ONLY_SOURCES)


def test_every_source_names_a_real_column():
    for key, d in CATALOG.items():
        for source in d.sources:
            table, column = source.split(".")
            assert table in Base.metadata.tables, f"{key}: unknown table {table}"
            assert column in Base.metadata.tables[table].columns, f"{key}: no column {source}"


def test_exactly_one_market_feature_and_it_reads_only_odds_history():
    market = [d for d in CATALOG.values() if d.uses_market]
    assert [d.key for d in market] == ["opening_home_no_vig"]
    assert all(s.startswith("game_odds_history.") for s in market[0].sources)


def test_features_for_excludes_the_market_feature_from_the_performance_variant():
    performance = features_for("nfl", "performance")
    blended = features_for("nfl", "blended")
    assert "opening_home_no_vig" not in performance and len(performance) == len(NFL) - 1
    assert "opening_home_no_vig" in blended and len(blended) == len(NFL)
    assert features_for("nba", "performance") == list(NBA)
    assert features_for("nba", "blended") == list(NBA)
    assert features_for("nfl", "performance") == [k for k in NFL if not NFL[k].uses_market]
    with pytest.raises(ValueError):
        features_for("nfl", "market")


def test_weather_features_start_in_2022_and_nothing_else_has_a_floor():
    for key, d in NFL.items():
        assert d.min_season == (2022 if key.startswith("wx_") else None), key


def test_no_ftn_reference_anywhere_under_src_lab():
    offenders = []
    for path in SRC_LAB.rglob("*.py"):
        if FTN_RE.search(path.read_text(encoding="utf-8")):
            offenders.append(str(path.relative_to(SRC_LAB)))
    assert not offenders, offenders


def test_nba_entries_are_declared_point_in_time_and_use_no_market():
    assert list(NBA) == ["nba_elo_diff", "nba_rest_diff", "nba_net_rtg_season_diff", "nba_net_rtg_l10_diff",
                         "nba_b2b_home", "nba_b2b_away"]
    for key, d in NBA.items():
        assert d.sport == "nba" and d.available_rule.strip(), key
        assert not d.uses_market, key
        assert not (set(d.sources) & BENCHMARK_ONLY_SOURCES), key
        assert not any(s.startswith(("game_odds.", "game_odds_history.")) for s in d.sources), key


def test_availability_entries_are_declared_point_in_time_and_use_no_market():
    avail = {k: d for k, d in NFL.items() if k.startswith("avail_")}
    assert set(avail) == {"avail_out_diff", "avail_dq_diff", "avail_qb_out_diff"}
    for key, d in avail.items():
        assert d.sources and d.available_rule.strip(), key
        assert "strictly before" in d.available_rule, key
        assert d.uses_market is False, key
        assert not set(d.sources) & BENCHMARK_ONLY_SOURCES, key
        assert "player_status_snapshots.snapshot_at" in d.sources, key
        assert not any(s.startswith(("players.", "player_status.")) for s in d.sources), key
