"""Replayed rows: what a frozen version's backtest said for a week that has no official live row (plan 17-06).

Learner notes
-------------
* The live record only counts predictions written BEFORE kickoff by the live writer. A model published after the
  2026 season began has no official rows for the weeks already played, so the page can show a clearly labelled
  replay: the probability the frozen backtest run produced for that game (Option A of the research: read the
  existing `backtest_predictions`, no new table).
* A replay is never a promise and never counts. This helper only SELECTs: it writes nothing, and it never reads
  or writes `live_predictions` rows except to exclude games that already have an official one, so the track
  record (`live.track_record`) cannot change because of it.
* Limit: replays cover only the weeks present in the frozen run (`model_versions.backtest_run_id`). Weeks that
  were played after that run are shown only once the official rows exist; re-running the backtest is a manual
  owner step, not part of this module.
* A played game with no official row and no row in the frozen run returns nothing. The caller then shows the
  final score with "No prediction was recorded for this game." and never a made-up replay.
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

from sqlalchemy import bindparam, text

_REPLAY_SQL = text(
    "SELECT game_id, kickoff_utc, p_home, p_market FROM backtest_predictions "
    "WHERE run_id = :run AND season = :season AND week = :week ORDER BY kickoff_utc, game_id")
_OFFICIAL_SQL = text(
    "SELECT game_id FROM live_predictions WHERE model_version_id = :v AND game_id IN :ids"
).bindparams(bindparam("ids", expanding=True))


def replayed_rows(db, version: Any, season: int, week: int, *,
                  final_game_ids: Optional[Iterable[str]] = None) -> list[dict]:
    """[{game_id, kickoff_utc, p_home, p_market}] from the version's frozen backtest run; read-only.

    Empty when the version has no backtest run. A game that already has an official live prediction for this
    version is left out (the official row wins). When `final_game_ids` is given, only games in that set (the
    caller's already-final games) are returned, so a game that has not been played never gets a replay.
    """
    run_id = getattr(version, "backtest_run_id", None)
    if run_id is None:
        return []
    rows = db.execute(_REPLAY_SQL, {"run": int(run_id), "season": int(season), "week": int(week)}).fetchall()
    if not rows:
        return []
    official = {r.game_id for r in db.execute(
        _OFFICIAL_SQL, {"v": int(version.id), "ids": [r.game_id for r in rows]}).fetchall()}
    final = None if final_game_ids is None else set(final_game_ids)
    return [{"game_id": r.game_id, "kickoff_utc": r.kickoff_utc, "p_home": float(r.p_home),
             "p_market": None if r.p_market is None else float(r.p_market)}
            for r in rows if r.game_id not in official and (final is None or r.game_id in final)]
