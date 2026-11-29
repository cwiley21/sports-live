# nflverse fixture excerpts

These files are small EXCERPTS of real nflverse release assets (https://github.com/nflverse/nflverse-data/releases), recorded by `record_fixtures.py`.
Games: 2025_01_DAL_PHI, 2025_01_SF_SEA (2025 REG) and 2016_01_CAR_DEN (2016 REG). Since Phase 15 `games_excerpt.csv` also exercises the closing-line, roof, rest and kickoff-time columns (nflverse schedules are CC BY 4.0).

Licences: nflverse data is CC BY 4.0. NGS data comes via nflverse and carries no licence label of its own. FTN charting data is CC BY-SA 4.0: **FTN Data via nflverse** (https://ftndata.com). The FTN excerpt is capped at 60 rows and modified (filtered to two games). The participation excerpt is capped at 80 rows and keeps five columns; its was_pressure is NGS-sourced through 2022 and FTN-sourced (CC BY-SA 4.0) from 2023, so treat 2025 values as FTN Data via nflverse.

| File | Source asset | Source sha256 | Licence |
| --- | --- | --- | --- |
| pbp_2025_excerpt.csv.gz | pbp/play_by_play_2025.csv.gz | 2f135887790a013fd004e609e37096bb4816d5cc80b9f19122e1bad478961978 | CC BY 4.0 |
| pbp_2016_excerpt.csv.gz | pbp/play_by_play_2016.csv.gz | dc1703d9aae3ec697ac2787617f82b6f074d0c151e1a54f8217f570a63dcb5ed | CC BY 4.0 |
| stats_player_week_2025_excerpt.csv | stats_player/stats_player_week_2025.csv.gz | c7401e321bdb369443f3280b9acd74ba6e16d82e710383bf1c01acabfebeac0b | CC BY 4.0 |
| stats_player_reg_2025_excerpt.csv | stats_player/stats_player_reg_2025.csv.gz | fdef6a98e9de7200aaf062d20d2a35831096d7424f43bbfad5d1881e00d3a9d8 | CC BY 4.0 |
| ngs_passing_excerpt.csv | nextgen_stats/ngs_passing.csv.gz | 2e702b90f097acb2ac8ffaa61f17f1615f2a7e2e9048231d450cd50d8eeb1d08 | CC BY 4.0 |
| ngs_receiving_excerpt.csv | nextgen_stats/ngs_receiving.csv.gz | f36ee59754521ba05da0c07865c51a62df7fd95c6c5d1f45d1263dbb02ffef7c | CC BY 4.0 |
| ngs_rushing_excerpt.csv | nextgen_stats/ngs_rushing.csv.gz | 6c7512cc0742718d92fe744d9e8949cfd2c112681e9d33b518f6812a162d124d | CC BY 4.0 |
| ftn_charting_2025_excerpt.csv | ftn_charting/ftn_charting_2025.csv | 62a66416043ff08d43303bf5f3af5390e3fe0f29461a1fc6e295a15cac6ea994 | CC BY-SA 4.0 |
| pbp_participation_2025_excerpt.csv | pbp_participation/pbp_participation_2025.csv | 59069adfee7b0f464befba8a5e8be331e523633cc6a7ab403d37bcbcdfbe66ac | CC BY 4.0 (was_pressure FTN-sourced from 2023, CC BY-SA 4.0) |
| players_excerpt.csv | players/players.csv.gz | 9a1d0cce5c032691c3712cd12b4cbb7d3b953c6d59ed89be0c7b28bab0ed4098 | CC BY 4.0 |
| games_excerpt.csv | schedules/games.csv.gz | 983878bcd2b469ab793cc9076c20add67dde25b9adf1e1c3701ac05918871989 | CC BY 4.0 |
