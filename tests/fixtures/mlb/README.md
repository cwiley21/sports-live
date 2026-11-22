# MLB ESPN fixtures (Phase 6, plan 06-01)

Captured 2026-10-20 from the public ESPN site/core APIs by a one-off script (not committed).
Scanned every daily scoreboard 2025-02-20..2025-11-05 and 2026-02-20..2026-10-20 (502 days).
Summaries were trimmed: `rosters`, `news`, `playsMap`, `atBats`, `winprobability`, `videos`, `article`
were dropped and `plays` was cut to the first 15 entries. `header`, `boxscore`, `gameInfo`, `pickcenter`,
`odds`, `injuries`, `leaders`, `seasonseries`, `standings` are untouched.

## Provenance

| File | ESPN event id | Date | REAL / SYNTHETIC |
| --- | --- | --- | --- |
| summary_final_regular.json | 401816943 (TB @ ATH) | 2026-09-15 | REAL (smoke-run id for 06-12) |
| summary_final_twoway.json | 401816013 (SD @ LAD, Ohtani id 39832 in batting AND pitching groups) | 2026-07-03 | REAL (smoke-run id for 06-12) |
| summary_final_extras.json | 401694912 (10 linescores for one competitor) | 2025-03-27 | REAL |
| summary_final_postseason.json | 401908027 (TB @ CLE, season.type 3) | 2026-10-17 | REAL (smoke-run id for 06-12) |
| summary_final_spring.json | 401704049 (TB @ NYY, season.type 1) | 2025-02-21 | REAL |
| summary_tied.json | 401704171 (MIA @ NYM, 1-1 final, spring) | 2025-02-23 | REAL (58 real ties found, all spring training) |
| summary_pre.json | 401816943 (copy of regular final) | n/a | SYNTHETIC: no scheduled game exists (offseason). status set to STATUS_SCHEDULED/pre, scores "0", linescores removed, boxscore.players=[], plays=[] |
| summary_in_progress.json | 401816943 (copy of regular final) | n/a | SYNTHETIC: no live game exists. status STATUS_IN_PROGRESS/in/completed false, period 5, linescores cut to 4 |
| summary_postponed.json | 401695026 (STL @ BOS) | 2025-04-05 | REAL (STATUS_POSTPONED, boxscore.players groups have empty athletes) |
| summary_suspended.json | 401695613 (CLE @ MIN; real wasSuspended game) | 2025-05-19 | SYNTHETIC: ESPN has no STATUS_SUSPENDED sample in 502 days of scoreboards. The real game is a resumed game that ended STATUS_FINAL; status replaced by STATUS_SUSPENDED/post/completed false, description+detail "Suspended". The name STATUS_SUSPENDED is NOT observed, it is an assumption. |
| scoreboard_day.json | 6 of 12 events | 2025-05-19 | REAL (first event 401695613 has `competitions[0].wasSuspended: true`) |
| scoreboard_doubleheader.json | 401766602 + 401695041 (STL @ BOS) | 2025-04-06 | REAL |
| roster_team.json | LAD (team 19) | 2026-10-20 | REAL |
| teams_list.json | 30 clubs | 2026-10-20 | REAL |
| core_events_page.json | 2025 type 2, limit 5, pageCount 492 | 2026-10-20 | REAL (items are `$ref` links only) |

## Facts observed

### (a) status.type values seen (502 scoreboard days, ~5,930 events)

| name | id | state | completed | notes |
| --- | --- | --- | --- | --- |
| STATUS_FINAL | 3 | post | true | description/detail "Final" |
| STATUS_POSTPONED | 6 | post | false | description/detail "Postponed" (60 events: 1 spring, 58 regular, 1 postseason 2026-10-16) |
| STATUS_CANCELED | - | post | false | detail "Canceled" (15 spring-training rainouts, one 2026-09-27 regular game) |

Never observed (offseason, nothing live): STATUS_SCHEDULED, STATUS_IN_PROGRESS, STATUS_DELAYED / rain delay,
STATUS_SUSPENDED. No status detail/description anywhere contained "delay". The synthetic fixtures use the
conventional ESPN names STATUS_SCHEDULED (id 1, pre) and STATUS_IN_PROGRESS (id 2, in); these are assumptions.
Postponed/canceled games report state `post` with completed `false`, so state alone must never trigger settlement.

### (b) wasSuspended

`wasSuspended: true` lives on the SCOREBOARD competition: `events[].competitions[0].wasSuspended` (5 resumed games
found, all regular season, all now STATUS_FINAL: 401695613, 401695844, 401696179, 401696561, 401815778).
It is NOT in the summary `header.competitions[0]` (key absent), but a suspended+resumed game's summary header
competition has an `endDate` key (a normal game does not). The field is absent (not false) on normal games.
Fallback for a still-suspended game: lower-cased "suspend" substring in `status.type.name/detail/description/shortDetail`.
Since a live STATUS_SUSPENDED sample was never observed, plans 06-05/06-08 keep the sticky `games.was_suspended` flag.
A suspended game appears on BOTH its original date and its resume date scoreboards under the same event id.

### (c) season.type of special events; MLB club team ids

- All-Star Game: `season.type == 2` (regular season), `competitions[0].type = {id: "4", abbreviation: "ALLSTAR"}`,
  teams AL/NL ids `32`/`31`, NOT in teams_list.json (events 401696358 on 2025-07-15, 401817370 on 2026-07-14).
  Filter on team ids being in the 30 club ids; do not rely on season.type.
- International series (Tokyo 2025 "LAD VS CHC", etc.) are season.type 2 with real club team ids (neutral site; shortName uses "VS").
- No spring game against a non-MLB team (college/WBC) was seen in the scanned range; every other event used club ids.

#### MLB club team ids

`1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30`
(ARI 29, ATH 11, ATL 15, BAL 1, BOS 2, CHC 16, CHW 4, CIN 17, CLE 5, COL 27, DET 6, HOU 18, KC 7, LAA 3, LAD 19,
MIA 28, MIL 8, MIN 9, NYM 21, NYY 10, PHI 22, PIT 23, SD 25, SF 26, SEA 12, STL 24, TB 30, TEX 13, TOR 14, WSH 20).
Athletics abbreviation is `ATH`.

### (d) boxscore.players

`boxscore.players[]` = one entry per team: `{team, statistics: [group, group], displayOrder}`.
Groups: `type` is `batting` and `pitching` (in that order). Each group has `names`, `keys`, `labels`, `descriptions`, `totals`, `athletes`.

- batting keys: `['hits-atBats', 'atBats', 'runs', 'hits', 'RBIs', 'homeRuns', 'walks', 'strikeouts', 'pitches', 'avg', 'onBasePct', 'slugAvg']`
- batting labels: `['H-AB', 'AB', 'R', 'H', 'RBI', 'HR', 'BB', 'K', '#P', 'AVG', 'OBP', 'SLG']`
- pitching keys: `['fullInnings.partInnings', 'hits', 'runs', 'earnedRuns', 'walks', 'strikeouts', 'homeRuns', 'pitches-strikes', 'ERA', 'pitches']`
- pitching labels: `['IP', 'H', 'R', 'ER', 'BB', 'K', 'HR', 'PC-ST', 'ERA', 'PC']`

`athletes[].stats` is a list of strings aligned index-for-index with `labels`/`keys` (e.g. `'1-2'` for H-AB; IP is `'6.0'`/`'1.1'`
= innings.thirds; `PC-ST` is `'75-50'` pitches-strikes). Season-to-date AVG/OBP/SLG/ERA come through as strings (may be `''` in `totals`).
Athlete keys: `active, athlete{id, displayName, position}, starter, batOrder, position{id,abbreviation}, atBats[], stats, notes`.
`starter` is present (bool) on both batting and pitching athletes; `batOrder` is 0 for pitchers and subs share the slot of the player replaced.
`notes` (optional): batting `[{type:'lineup', text:'a-struck out swinging for Song in the 9th'}]`; pitching
`[{type:'pitchingDecision', text:'W, 3-1'}]` (also `L, 6-2, B, 5`, `H, 6`, `S, 12`).
Decisions also appear as `header.competitions[0].status.featuredAthletes[]` with `name` in winningPitcher/losingPitcher/savingPitcher.
2B/3B/SB/HBP are NOT per-athlete: they exist only as team totals in `boxscore.teams[].statistics[]` (names `doubles`, `triples`,
`stolenBases`, `hitByPitch`, `caughtStealing`, ...). Per-player doubles/SB/HBP are unobservable in the boxscore, so typed columns for them
cannot be filled from summaries (treat them as nullable). Two-way: the same athlete id appears in both groups of one team
(Ohtani 39832 in 401816013; also Enrique Hernandez, a position player pitching, id 31358 in 401816772 on 2026-09-01).
Postponed games: boxscore.players groups exist but `athletes` are empty.

### (e) linescores and period

`header.competitions[0].competitors[].linescores[]` = list of `{displayValue: "0", hits: n, errors: n}`, one per inning
played by that team (a home team that leads after the top of the 9th has one fewer; extras game 401694912 has 10 for one side). Order is inning order.
`status.period` was NOT present in the summary header status (keys were `type, featuredAthletes, periodPrefix`; periodPrefix "Top"/"Bot").
On scoreboard events `status.period` exists (e.g. 9 for finals). The synthetic in-progress fixture sets period 5.
`competitor.score` is a string; `winner` is a bool (False on both sides for a tie).

### (f) situation

Unobservable: no live game existed. `situation` is absent from the in-progress fixture (which is synthetic anyway).
Per CONTEXT, situation stays unused in v1.

### (g) Roster response shape

`/teams/{id}/roster` -> `{timestamp, status, season, athletes, coach, team}`; `athletes` is GROUPED:
`[{position: 'Pitchers'|'Catchers'|'Infielders'|'Outfielders'|'Designated Hitter', items: [athlete,...]}]`.
Athlete: `id, fullName, displayName, shortName, height, weight, age, dateOfBirth, debutYear, jersey, position, status, injuries, ...`.
`status` was `{id:'1', name:'Active', type:'active'}` for every player on the rosters sampled (LAD plus several others). Injured players
are NOT labelled via `status` here; instead `injuries` is a list like `[{status: 'Day-To-Day', date: '2026-05-28T20:38Z'}]` on an
otherwise Active athlete. IL labelling in the offseason roster is unobservable.

### (h) Doubleheader

Same-day events with the same teams have distinct event ids (401766602, 401695041), distinct `date`s (17:35Z, 23:00Z), identical
`shortName` ("STL @ BOS") and `competitions[0].notes[0].headline` of `Doubleheader - Game 1 - Makeup from April 5` / `Doubleheader - Game 2`.
The only reliable distinguishers are event id and start time.

### (i) Event counts for 2025 (core API `count`)

type 1 (spring): 473; type 2 (regular): 2459; type 3 (postseason): 47. Total 2979 per season (includes postponed/canceled entries),
about 15k for five seasons.

### (j) FINAL status

The single settle-able name is `STATUS_FINAL` (state `post`, completed true). No other status name had `completed: true`.
STATUS_POSTPONED and STATUS_CANCELED have state `post` but completed false. Plans 06-06/06-11 settle ONLY on STATUS_FINAL.
Tied finals are STATUS_FINAL with equal scores (58 observed, all spring training, season.type 1); no regular-season tie occurs.
