"""Phase 12.1 plan 04: the 45 team tendency catalog entries, definitions and metric mapping."""
from tests._pgdb import pg_engine

import pytest

from src.analytics.nfl.catalog import CATALOG, FORMATS, GROUPS

NEW_GROUPS = ("pace", "calling", "passing", "outcomes")
NEW = {k: e for k, e in CATALOG.items() if e.entity == "team" and e.group in NEW_GROUPS}

OFF_ONLY = {"team_off_pace", "team_off_pace_neutral", "team_off_proe", "team_off_fourth_down_go_rate",
            "team_off_shotgun_rate", "team_off_no_huddle_rate"}
DEF_ONLY = {"team_def_pass_rushers"}
SEASON_L10 = {"team_off_fourth_down_go_rate", "team_off_red_zone_td_rate",
              "team_def_red_zone_td_rate_allowed"}
FTN = {"team_off_play_action_rate", "team_def_play_action_rate_faced", "team_off_screen_rate",
       "team_def_screen_rate_faced", "team_off_rpo_rate", "team_def_rpo_rate_faced",
       "team_def_pass_rushers"}
DIRECTIONS_31_45 = {
    "team_off_yards_per_play": "higher_better", "team_def_yards_per_play_allowed": "lower_better",
    "team_off_explosive_rate": "higher_better", "team_def_explosive_rate_allowed": "lower_better",
    "team_off_sack_rate": "descriptive", "team_def_sack_rate": "higher_better",
    "team_off_scramble_rate": "descriptive", "team_def_scramble_rate_faced": "descriptive",
    "team_off_turnover_rate": "lower_better", "team_def_takeaway_rate": "higher_better",
    "team_off_third_down_rate": "higher_better", "team_def_third_down_rate_allowed": "lower_better",
    "team_off_red_zone_td_rate": "higher_better", "team_def_red_zone_td_rate_allowed": "lower_better",
    "team_def_pass_rushers": "descriptive",
}


def test_counts_and_sides():
    assert len(NEW) == 45
    assert sum(e.role == "team_off" for e in NEW.values()) == 25
    assert sum(e.role == "team_def" for e in NEW.values()) == 20
    for k, e in NEW.items():
        assert k.startswith("team_off_") == (e.role == "team_off")
        assert e.cohort_unit == "teams" and e.season_floor is None and e.position_groups == ()


def test_side_and_window_and_source_sets():
    assert {k for k, e in NEW.items() if e.role == "team_off" and k in OFF_ONLY} == OFF_ONLY
    assert {k for k in NEW if k in OFF_ONLY | DEF_ONLY} == OFF_ONLY | DEF_ONLY
    assert CATALOG["team_def_pass_rushers"].role == "team_def"
    assert {k for k, e in NEW.items() if e.periods == ("season", "l10")} == SEASON_L10
    assert {k for k, e in NEW.items() if e.source_kind == "ftn"} == FTN
    assert CATALOG["team_off_no_huddle_rate"].source_kind == "pbp"
    assert not any("pressure" in k for k in CATALOG)


def test_directions_formats_labels():
    for k, d in DIRECTIONS_31_45.items():
        assert CATALOG[k].direction == d, k
    for e in NEW.values():
        assert e.format in FORMATS and e.group in GROUPS
        if e.direction != "descriptive":
            assert e.group == "outcomes"
    seen = set()
    for e in NEW.values():
        ident = (e.group, e.role, e.label)
        assert ident not in seen
        seen.add(ident)
    assert all(e.entity == "team" for e in NEW.values())
    assert {"pace", "calling", "outcomes", "volume"} <= set(GROUPS)


EXPECTED_MAPPING = {'team_off_plays_pg': ('off', 'plays', 'games'), 'team_def_plays_pg_faced': ('def', 'plays', 'games'), 'team_off_pass_att_pg': ('off', 'pass_att', 'games'), 'team_def_pass_att_pg_faced': ('def', 'pass_att', 'games'), 'team_off_rush_att_pg': ('off', 'rush_att', 'games'), 'team_def_rush_att_pg_faced': ('def', 'rush_att', 'games'), 'team_off_dropbacks_pg': ('off', 'dropbacks', 'games'), 'team_def_dropbacks_pg_faced': ('def', 'dropbacks', 'games'), 'team_off_pace': ('off', 'pace_sec', 'pace_n'), 'team_off_pace_neutral': ('off', 'npace_sec', 'npace_n'), 'team_off_pass_rate': ('off', 'dropbacks', 'plays'), 'team_def_pass_rate_faced': ('def', 'dropbacks', 'plays'), 'team_off_proe': ('off', 'sum_pass_oe', 'n_pass_oe'), 'team_off_early_down_pass_rate': ('off', 'early_db', 'early_n'), 'team_def_early_down_pass_rate_faced': ('def', 'early_db', 'early_n'), 'team_off_neutral_pass_rate': ('off', 'neu_db', 'neu_n'), 'team_def_neutral_pass_rate_faced': ('def', 'neu_db', 'neu_n'), 'team_off_fourth_down_go_rate': ('off', 'g4_go', 'g4_n'), 'team_off_adot': ('off', 'air_sum', 'air_n'), 'team_def_adot_faced': ('def', 'air_sum', 'air_n'), 'team_off_deep_pass_rate': ('off', 'deep_n', 'air_n'), 'team_def_deep_pass_rate_faced': ('def', 'deep_n', 'air_n'), 'team_off_shotgun_rate': ('off', 'shotgun_n', 'plays'), 'team_off_play_action_rate': ('off', 'pa_n', 'pa_d'), 'team_def_play_action_rate_faced': ('def', 'pa_n', 'pa_d'), 'team_off_screen_rate': ('off', 'scr_n', 'scr_d'), 'team_def_screen_rate_faced': ('def', 'scr_n', 'scr_d'), 'team_off_rpo_rate': ('off', 'rpo_n', 'rpo_d'), 'team_def_rpo_rate_faced': ('def', 'rpo_n', 'rpo_d'), 'team_off_no_huddle_rate': ('off', 'nohuddle_n', 'plays'), 'team_off_yards_per_play': ('off', 'yards', 'plays'), 'team_def_yards_per_play_allowed': ('def', 'yards', 'plays'), 'team_off_explosive_rate': ('off', 'expl', 'plays'), 'team_def_explosive_rate_allowed': ('def', 'expl', 'plays'), 'team_off_sack_rate': ('off', 'sacks', 'sack_d'), 'team_def_sack_rate': ('def', 'sacks', 'sack_d'), 'team_off_scramble_rate': ('off', 'scrambles', 'dropbacks'), 'team_def_scramble_rate_faced': ('def', 'scrambles', 'dropbacks'), 'team_off_turnover_rate': ('off', 'turnovers', 'plays'), 'team_def_takeaway_rate': ('def', 'turnovers', 'plays'), 'team_off_third_down_rate': ('off', 't3_conv', 't3_att'), 'team_def_third_down_rate_allowed': ('def', 't3_conv', 't3_att'), 'team_off_red_zone_td_rate': ('off', 'rz_td', 'rz_trips'), 'team_def_red_zone_td_rate_allowed': ('def', 'rz_td', 'rz_trips'), 'team_def_pass_rushers': ('def', 'rush_sum', 'rush_n')}


def test_mapping_and_definitions():
    from src.analytics.nfl.team_queries import TEAM_METRICS, LEGACY_TEAM_KEYS
    from src.analytics.metrics.nfl_advanced import DEFINITIONS
    from src.models import NflverseTeamGame
    assert {k: TEAM_METRICS[k] for k in NEW} == EXPECTED_MAPPING
    assert len(LEGACY_TEAM_KEYS) == 5
    assert set(TEAM_METRICS) == {k for k, e in CATALOG.items() if e.entity == "team"}
    columns = set(NflverseTeamGame.__table__.columns.keys()) | {"games"}
    for key, (_, num, den) in EXPECTED_MAPPING.items():
        assert num in columns and den in columns
        assert DEFINITIONS[key]
        if key in FTN:
            assert "FTN" in DEFINITIONS[key]


def test_definition_thresholds_and_denominators_are_explicit():
    from src.analytics.metrics.nfl_advanced import DEFINITIONS as definitions
    required = {
        'team_off_pace_neutral': ('win probability', 'two minutes', 'next snap'),
        'team_off_neutral_pass_rate': ('win probability', 'two minutes'),
        'team_off_explosive_rate': ('20', '10'),
        'team_off_fourth_down_go_rate': ('punt', 'field goal', 'long-yardage'),
        'team_off_red_zone_td_rate': ('20', 'drive'),
        'team_off_pace': ('next snap', 'drive'),
        'team_off_proe': ('expected', 'not zero'),
        'team_off_sack_rate': ('sacks plus',),
        'team_off_pass_rate': ('share', 'pass and run plays'),
        'team_def_pass_rate_faced': ('share', 'pass and run plays'),
    }
    for key, phrases in required.items():
        assert all(phrase in definitions[key].lower() for phrase in phrases), key


def test_missing_numerator_is_not_zero():
    from tests.test_nflverse_team_queries import db, seed, CODES
    from src.analytics.nfl.team_queries import team_values
    from sqlalchemy.orm import Session
    from src.models import NflverseTeamGame
    engine = pg_engine()

    with Session(engine) as session:
        seed(session, games=1, codes=CODES[:2])
        session.flush()
        row = session.query(NflverseTeamGame).filter_by(team=CODES[1], side="off").one()
        row.pass_att = 0
        session.flush()
        values = team_values(session, "team_off_pass_att_pg", 2025, "REG", "season")
        assert CODES[0] not in values
        assert values[CODES[1]] == (0.0, 1)
        assert len(team_values(session, "team_off_plays_pg", 2025, "REG", "season")) == 2


def test_player_volume_entries_and_columns():
    from src.analytics.nfl.queries import SPECS
    from src.analytics.metrics.nfl_advanced import DEFINITIONS
    from src.models import NflversePlayerStat
    expected = {
        "vol_qb_pass_att_pg": ("descriptive", 100, "attempts", "attempts"),
        "vol_qb_pass_yds_pg": ("higher_better", 100, "passing_yards", "attempts"),
        "vol_qb_pass_td_pg": ("higher_better", 100, "passing_tds", "attempts"),
        "vol_rb_carries_pg": ("descriptive", 50, "carries", "carries"),
        "vol_rb_rush_yds_pg": ("higher_better", 50, "rushing_yards", "carries"),
        "vol_rb_targets_pg": ("descriptive", 20, "targets", "targets"),
        "vol_rec_targets_pg": ("descriptive", 40, "targets", "targets"),
        "vol_rec_receptions_pg": ("descriptive", 40, "receptions", "targets"),
        "vol_rec_rec_yds_pg": ("higher_better", 40, "receiving_yards", "targets"),
        "vol_rec_air_yds_pg": ("descriptive", 40, "receiving_air_yards", "targets"),
    }
    assert {k for k, e in CATALOG.items() if e.group == "volume"} == set(expected)
    for key, (direction, floor, num, ncol) in expected.items():
        entry, spec = CATALOG[key], SPECS[key]
        assert (entry.direction, entry.season_floor) == (direction, floor)
        assert (entry.entity, entry.source_kind, entry.format) == ("player", "published", "per_game")
        assert entry.periods == ("season", "l5", "l10")
        assert (spec.kind, spec.num, spec.ncol) == ("volume", num, ncol)
        assert hasattr(NflversePlayerStat, num) and hasattr(NflversePlayerStat, ncol)
        assert "per game" in DEFINITIONS[key] and "no volume still count" in DEFINITIONS[key]
