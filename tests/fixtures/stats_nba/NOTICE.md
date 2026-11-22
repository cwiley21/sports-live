# stats.nba.com captured fixtures

- **Capture date:** 2026-11-17
- **Season:** 2026 (2025-26 Regular Season)
- **Captured by:** `tests/_nba_fixture_capture.py capture --season 2026 --team 1610612738 --player 1628369` (Boston Celtics, Jayson Tatum), from a home connection, through the production client (same headers, pacing and breaker). All 8 requests succeeded on the first attempt; no contract misses were reported.

## Endpoints (8 requests)

| File | Endpoint | Result sets (rows kept) |
|------|----------|-------------------------|
| team_advanced.json | leaguedashteamstats (Advanced) | LeagueDashTeamStats (30) |
| team_four_factors.json | leaguedashteamstats (Four Factors) | LeagueDashTeamStats (30) |
| player_advanced.json | leaguedashplayerstats (Advanced) | LeagueDashPlayerStats (30, trimmed) |
| lineups_team.json | leaguedashlineups | Lineups (40, trimmed) |
| onoff_team.json | teamplayeronoffdetails | Overall (1), PlayersOnCourt (21), PlayersOffCourt (21) |
| shotchart_team.json | shotchartdetail (PlayerID=0) | Shot_Chart_Detail (200, trimmed), LeagueAverages (20) |
| shotchart_player.json | shotchartdetail (PlayerID=1628369) | Shot_Chart_Detail (200, trimmed), LeagueAverages (20) |
| commonplayerinfo.json | commonplayerinfo | CommonPlayerInfo (1), PlayerHeadlineStats (1), AvailableSeasons (35) |

**shotchartdetail with PlayerID=0:** returned whole-team shots (200 rows kept after trimming), so assumption A1 holds.

`derived_reference.json` was produced by `export-derived --season 2026` (read-only) from the app's own rollup tables. It contains 30 teams. Player references are empty (30 unresolved): stats.nba.com player identities had not yet been linked to ESPN players in the app database at capture time.

## Notices

Public NBA statistics only; no personal data beyond public player names and birth dates; no cookies or credentials.

stats.nba.com is an unofficial, undocumented endpoint; fixtures are kept for offline testing only.
