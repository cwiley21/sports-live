"""Read-only NBA data coverage report for the Analytics Lab (plan 15.1-09).

Run it with:  python scripts/lab_nba_coverage.py   (from the repo root)

Learner note. Before the NBA backtest is run against the live database we want to know what data
exists: how many finished regular-season games each season has, how many of them have a stored
tip-off time, how many nba_team_game rollup rows exist (and how many carry possessions), and how many
odds snapshots were captured. The whole script runs inside a READ ONLY transaction, so even a bug here
cannot change a row. Nothing is read at import time and no caller-supplied value reaches SQL.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Callable, Optional, TextIO

from sqlalchemy import text

if __package__ in (None, ""):  # allow `python scripts/lab_nba_coverage.py` from the repo root
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

MIN_GAMES_FOR_SEASON = 300  # a season with fewer completed games is too thin to backtest on

# One fixed query per metric, grouped by season; regular season only (season_type = 2).
_GAMES_SQL = text(
    "SELECT season, COUNT(*) AS completed, COUNT(game_date) AS with_tip "
    "FROM games WHERE sport = 'nba' AND season_type = 2 AND completed IS TRUE "
    "GROUP BY season"
)
_TEAM_GAME_SQL = text(
    "SELECT season, COUNT(*) AS team_rows, COUNT(poss_game) AS with_poss "
    "FROM nba_team_game WHERE season_type = 2 GROUP BY season"
)
_ODDS_SQL = text(
    "SELECT g.season AS season, COUNT(*) AS odds_rows "
    "FROM game_odds_history h JOIN games g ON g.espn_id = h.game_id AND g.sport = h.sport "
    "WHERE h.sport = 'nba' AND g.season_type = 2 GROUP BY g.season"
)


def collect_coverage(session) -> list[dict]:
    """Return one dict per season. READ ONLY is the first statement of the transaction."""
    session.execute(text("SET TRANSACTION READ ONLY"))
    rows: dict[int, dict] = {}

    def row(season) -> dict:
        return rows.setdefault(int(season), {
            "season": int(season), "completed": 0, "with_tip": 0,
            "team_rows": 0, "with_poss": 0, "odds_rows": 0,
        })

    for r in session.execute(_GAMES_SQL):
        if r.season is not None:
            row(r.season).update(completed=int(r.completed), with_tip=int(r.with_tip))
    for r in session.execute(_TEAM_GAME_SQL):
        if r.season is not None:
            row(r.season).update(team_rows=int(r.team_rows), with_poss=int(r.with_poss))
    for r in session.execute(_ODDS_SQL):
        if r.season is not None:
            row(r.season).update(odds_rows=int(r.odds_rows))
    return [rows[s] for s in sorted(rows)]


def format_report(rows: list[dict]) -> str:
    head = f"{'season':>6} {'completed':>9} {'with_tip':>8} {'team_rows':>9} {'with_poss':>9} {'odds_rows':>9}"
    lines = [head]
    for r in rows:
        lines.append(f"{r['season']:>6} {r['completed']:>9} {r['with_tip']:>8} "
                     f"{r['team_rows']:>9} {r['with_poss']:>9} {r['odds_rows']:>9}")
    usable = [r["season"] for r in rows if r["completed"] >= MIN_GAMES_FOR_SEASON]
    if usable:
        lines.append(f"Seasons with at least {MIN_GAMES_FOR_SEASON} completed games: "
                     f"first {min(usable)}, last {max(usable)}")
    else:
        lines.append(f"No season has {MIN_GAMES_FOR_SEASON} completed games.")
    missing = [r["season"] for r in rows if r["completed"] >= MIN_GAMES_FOR_SEASON and r["team_rows"] == 0]
    if missing:
        lines.append("Usable seasons with no nba_team_game rows (derive backfill needed): "
                     + ", ".join(str(s) for s in missing))
    return "\n".join(lines)


def main(session_factory: Optional[Callable] = None, out: Optional[TextIO] = None) -> int:
    if session_factory is None:
        from src.core.database import SessionLocal
        session_factory = SessionLocal
    out = out or sys.stdout
    session = session_factory()
    try:
        rows = collect_coverage(session)
        print(format_report(rows), file=out)
    finally:
        session.rollback()  # ends the read-only transaction; nothing to commit
        session.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
