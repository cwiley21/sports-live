# Sportradar fixtures

These files are hand-written. They contain no Sportradar data (no Sportradar data of any kind is included).

Structure follows Sportradar's public NBA v8 documentation and the v8 XSD (zip dated 2026-10-15). Doc pages used: nba-league-hierarchy, nba-team-profile, nba-seasonal-statistics, nba-daily-schedule, nba-game-summary, nba-play-by-play.

Field names mirror the public documentation and are not a licence grant. All ids are invented. Percent fields in the fixtures are fractions (0.582, not 58.2).

Real captured payloads must never be committed. Local captures go under `tests/fixtures/sportradar/_live/`, which is gitignored.
