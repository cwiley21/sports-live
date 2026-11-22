# Synthetic stats.nba.com fixtures

Hand-written synthetic data, not captured; superseded by the real captures in tests/fixtures/stats_nba/captured/ (plan 14-09).

They exist only so the offline parser and endpoint tests can run before real captures arrive.
Names, ids and numbers are invented (player ids start at 1000001; team ids are the real
`1610612xxx` NBA.com ids so the team crosswalk can be exercised). The shape is the legacy
`{"resource", "parameters", "resultSets": [{"name", "headers", "rowSet"}]}` form.

Known simplifications (player `TM_TOV_PCT` uses percentage points, like the real feed):

- `team_advanced.json` carries both the Advanced columns and the two Four Factors opponent
  columns (`OPP_EFG_PCT`, `OPP_TOV_PCT`) in one set; the real endpoint returns them from two calls.
- `onoff_team.json` set names and columns follow the layout later confirmed
  by the captured payload (plan 14-09).
- `shotchart_team.json` has a restricted-area shot at (0, 5) and a right-corner three at (235, 20),
  in the tenths-of-feet coordinate scale of `LOC_X` / `LOC_Y`.
