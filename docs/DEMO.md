# Demo walkthrough

A five-minute tour of Sports Live. The deployed demo shows the public pages only (sections 1 to
3). Sign-in features (sections 4 to 6) are shown in the demo video; both links are in the
[README](../README.md#live-demo). To run everything yourself, start the app locally (see
[DEPLOYMENT.md](DEPLOYMENT.md)). Live and pregame data depend on the real sports calendar, so
some steps change with the season.

## 1. Scores (no sign-in)

Open `/scores`. Each sport with games on the slate gets its own scoreboard, in order of what's
live. In-progress games update over server-sent events. The status pill reads **Live** while the
stream is healthy and falls back to 30-second polling if it drops. A news column runs alongside.

Things to point out: live NFL situation (down, distance, red zone), MLB innings rather than
quarters, and the empty and error states (an off day shows "No games scheduled"; an unreachable
API shows a retry button).

## 2. A game page

Click any game. The URL is `/games/<sport>/<id>`. Copy it into a fresh tab to show that shared
links load directly.

The tabs depend on the game's state:

- **Pregame:** Preview with matchup context, season leaders, and odds.
- **Live:** live tab plus box score, refreshed by SSE.
- **Final:** recap with linescore and top performers, plus box score.

## 3. Players and teams

Click a player name (or use the top-bar search). The player page has a game log, season totals,
splits with an opponent picker, and recent news. NFL players and teams also have an **Advanced**
tab built from nflverse data: efficiency metrics, team tendencies, and volume compared with the
league or position.

## 4. Picks (sign in; shown in the demo video)

Sign in with Google, GitHub or Discord. Then on **Picks**:

1. Add a moneyline, spread or total to the slip and set a stake. The returns preview shows
   profit and total payout.
2. Build a same-game parlay from player props. Try adding a duplicate leg or going past the leg
   cap; the slip refuses it, and so does the server.
3. Combine straight picks from different games into a game parlay.

Picks lock at game start. A scheduled job settles them after the game, including pushes, voided
legs and postponements.

## 5. My Stats (sign in; shown in the demo video)

Record, profit and loss in virtual points, and a Power/Flex breakdown for SGPs.

## 6. Admin (admin role; shown in the demo video)

Provider health and job status, the identity-link review queue (matching players and teams
across providers), role management, and settlement mismatches.

## Public demo versus demo video

| Where | What it shows |
| --- | --- |
| Deployed demo | Scores, game pages, players, teams, and analytics. Sign-in, picks, Lab and admin pages are hidden and show a short note pointing to the video. |
| Demo video | Sign-in, picks and parlays, bankroll and My Stats, the Analytics Lab, and admin tools. |

The deployed frontend and API sit on separate free subdomains, so the session cookie cannot
cross sites. That is why signed-in features appear only in the video.
