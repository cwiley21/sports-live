"""Phase 12 NFL metrics from nflverse: one MetricDefinition per presentation-catalog entry."""
from __future__ import annotations

from src.analytics import registry
from src.analytics.nfl.catalog import CATALOG

STALE_AFTER_SECONDS = 4 * 86400  # A5: four days

_BLITZ = (
    "Share of the defense's dropbacks faced with at least one blitzer, computed by NFL-Live "
    "from FTN charting; compare teams within a season only."
)

DEFINITIONS: dict[str, str] = {
    "epa_per_dropback": "Average expected points added per dropback (passes, sacks and scrambles).",
    "success_rate_dropback": "Share of dropbacks that gained expected points.",
    "cpoe": "Completion percentage over expected on pass attempts, in percentage points.",
    "adot": "Average depth of target: mean air yards per pass attempt.",
    "epa_per_rush": "Average expected points added per designed rush.",
    "success_rate_rush": "Share of designed rushes that gained expected points.",
    "epa_per_target": "Average expected points added per target.",
    "success_rate_target": "Share of targets that gained expected points.",
    "target_share": "Share of the team's targets that went to the player.",
    "air_yards_share": "Share of the team's air yards on throws to the player.",
    "wopr": "Weighted opportunity rating: 1.5 times target share plus 0.7 times air-yards share.",
    "ngs_time_to_throw": "Average seconds from snap to throw (Next Gen Stats).",
    "ngs_separation": "Average yards of separation from the nearest defender at the catch (Next Gen Stats).",
    "ngs_yac_above_expectation": "Average yards after catch above the expected amount (Next Gen Stats).",
    "ngs_ryoe_per_att": "Rushing yards over expected per attempt (Next Gen Stats, 2018 onward).",
    "team_off_epa_per_play": "Average expected points added per offensive play.",
    "team_off_success_rate": "Share of offensive plays that gained expected points.",
    "team_def_epa_per_play_allowed": "Average expected points added per play allowed; lower is better.",
    "team_def_success_rate_allowed": "Share of opponent plays that gained expected points; lower is better.",
    "team_def_blitz_rate": _BLITZ,
}


# Team tendencies: definitions share the code-owned counter conventions.
DEFINITIONS.update({
    "team_off_plays_pg": 'Pass and run plays, excluding two-point attempts, per completed game.',
    "team_def_plays_pg_faced": 'Pass and run plays, excluding two-point attempts, per completed game. Measured for the opponent offense faced by this defense.',
    "team_off_pass_att_pg": 'Pass attempts excluding sacks per completed game.',
    "team_def_pass_att_pg_faced": 'Pass attempts excluding sacks per completed game. Measured for the opponent offense faced by this defense.',
    "team_off_rush_att_pg": 'Rush attempts per completed game, including scrambles and kneels.',
    "team_def_rush_att_pg_faced": 'Rush attempts per completed game, including scrambles and kneels. Measured for the opponent offense faced by this defense.',
    "team_off_dropbacks_pg": 'Dropbacks (passes, sacks and scrambles) per completed game.',
    "team_def_dropbacks_pg_faced": 'Dropbacks (passes, sacks and scrambles) per completed game. Measured for the opponent offense faced by this defense.',
    "team_off_pace": 'Seconds from a pass or run snap to the next snap in the same drive. Drive-ending plays are excluded; clock gaps are not capped.',
    "team_off_pace_neutral": 'Seconds to the next snap in the same drive in neutral situations: downs 1-2, win probability 20 to 80 percent, outside the last two minutes of each half, in regulation. Drive-ending plays are excluded; gaps are not capped.',
    "team_off_pass_rate": 'Dropbacks (passes, sacks and scrambles) as a share of pass and run plays, excluding two-point attempts.',
    "team_def_pass_rate_faced": 'Opponent dropbacks (passes, sacks and scrambles) as a share of pass and run plays faced, excluding two-point attempts.',
    "team_off_proe": 'Pass rate over expected from the nflverse model, in percentage points. Compare within a season: the league mean is not zero.',
    "team_off_early_down_pass_rate": 'Dropback share of plays on downs 1-2.',
    "team_def_early_down_pass_rate_faced": 'Dropback share of plays on downs 1-2. Measured for the opponent offense faced by this defense.',
    "team_off_neutral_pass_rate": 'Dropback share on downs 1-2 with win probability 20 to 80 percent, outside the last two minutes of each half, in regulation.',
    "team_def_neutral_pass_rate_faced": 'Dropback share on downs 1-2 with win probability 20 to 80 percent, outside the last two minutes of each half, in regulation. Measured for the opponent offense faced by this defense.',
    "team_off_fourth_down_go_rate": 'Share of all fourth-down decisions ending in a pass or run rather than a punt or field goal attempt, including long-yardage snaps; two-point tries excluded.',
    "team_off_adot": 'Mean air yards on non-sack pass attempts with recorded air yards.',
    "team_def_adot_faced": 'Mean air yards on non-sack pass attempts with recorded air yards. Measured for the opponent offense faced by this defense.',
    "team_off_deep_pass_rate": 'Share of recorded non-sack pass attempts with 20 or more air yards.',
    "team_def_deep_pass_rate_faced": 'Share of recorded non-sack pass attempts with 20 or more air yards. Measured for the opponent offense faced by this defense.',
    "team_off_shotgun_rate": 'Share of pass and run plays taken from shotgun.',
    "team_off_play_action_rate": 'Share of FTN-charted dropbacks marked play-action; only non-missing FTN flags count in the denominator.',
    "team_def_play_action_rate_faced": 'Share of FTN-charted dropbacks marked play-action; only non-missing FTN flags count in the denominator. Measured for the opponent offense faced by this defense.',
    "team_off_screen_rate": 'Share of FTN-charted dropbacks marked screen pass; only non-missing FTN flags count in the denominator.',
    "team_def_screen_rate_faced": 'Share of FTN-charted dropbacks marked screen pass; only non-missing FTN flags count in the denominator. Measured for the opponent offense faced by this defense.',
    "team_off_rpo_rate": 'Share of FTN-charted pass and run plays marked run-pass option; only non-missing FTN flags count in the denominator.',
    "team_def_rpo_rate_faced": 'Share of FTN-charted pass and run plays marked run-pass option; only non-missing FTN flags count in the denominator. Measured for the opponent offense faced by this defense.',
    "team_off_no_huddle_rate": 'Share of pass and run plays marked no-huddle in nflfastR play-by-play (2016 onward).',
    "team_off_yards_per_play": 'Yards gained per pass or run play, excluding two-point attempts.',
    "team_def_yards_per_play_allowed": 'Yards gained per pass or run play, excluding two-point attempts. Measured for the opponent offense faced by this defense.',
    "team_off_explosive_rate": 'Share of plays gaining at least 20 yards on a pass or 10 yards on a run.',
    "team_def_explosive_rate_allowed": 'Share of plays gaining at least 20 yards on a pass or 10 yards on a run. Measured for the opponent offense faced by this defense.',
    "team_off_sack_rate": 'Sacks divided by sacks plus non-sack pass attempts.',
    "team_def_sack_rate": 'Sacks divided by sacks plus non-sack pass attempts. Measured for the opponent offense faced by this defense.',
    "team_off_scramble_rate": 'Scrambles divided by dropbacks (passes, sacks and scrambles).',
    "team_def_scramble_rate_faced": 'Scrambles divided by dropbacks (passes, sacks and scrambles). Measured for the opponent offense faced by this defense.',
    "team_off_turnover_rate": 'Share of pass and run plays with an interception or lost fumble; one turnover at most per play.',
    "team_def_takeaway_rate": 'Share of pass and run plays with an interception or lost fumble; one turnover at most per play. Measured for the opponent offense faced by this defense.',
    "team_off_third_down_rate": 'Third-down conversions divided by recorded third-down converted or failed attempts.',
    "team_def_third_down_rate_allowed": 'Third-down conversions divided by recorded third-down converted or failed attempts. Measured for the opponent offense faced by this defense.',
    "team_off_red_zone_td_rate": 'Touchdown share of drives with a pass or run snap at or inside the opponent 20. A drive ending in an opponent touchdown is not an offensive touchdown.',
    "team_def_red_zone_td_rate_allowed": 'Touchdown share of drives with a pass or run snap at or inside the opponent 20. A drive ending in an opponent touchdown is not an offensive touchdown. Measured for the opponent offense faced by this defense.',
    "team_def_pass_rushers": 'Mean pass rushers on FTN-charted dropbacks with recorded rusher counts. Measured for the opponent offense faced by this defense.',
})


DEFINITIONS.update({
    key: (f"{entry.label} over the games the player appeared in during the window, from published "
          "weekly stats; games with no volume still count in the per game denominator.")
    for key, entry in CATALOG.items() if entry.group == "volume" and entry.entity == "player"
})


def register() -> None:
    binding = registry.SourceBinding(
        source_key="nflverse",
        stale_after_seconds=STALE_AFTER_SECONDS,
        freshness_job_type="nflverse_check",
    )
    existing = {m.key for m in registry.all_metrics()}
    for key, entry in CATALOG.items():
        if key in existing:
            continue
        registry.register_metric(
            registry.MetricDefinition(
                key=key,
                label=entry.label,
                unit=entry.unit,
                scope="season",
                entity_types=(entry.entity,),
                sports=("nfl",),
                sources=(binding,),
                calc_version=1,
                definition_text=DEFINITIONS[key],
                min_sample=entry.season_floor,
            )
        )
