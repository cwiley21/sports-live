"""Drive chart payloads (phase 22, DATA-05).

Finished games come from stored nflverse plays (fixed_drive grouping); live games and finished
games without stored plays come from the ESPN summary (drives.previous then drives.current).
The ESPN live path (drives.current) has not been checked against a real live payload, so every
live response carries live_verified=false. Defensive .get access throughout: ESPN is untrusted.
"""
import logging
import math
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Optional

from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.models import Game, NflverseGame, NflversePlay
from src.nflverse import identity
from src.nflverse.teams import normalise_abbr

logger = logging.getLogger(__name__)

PLAY_TYPES = ("pass", "run", "punt", "field_goal", "kickoff", "penalty", "other")
SCORING_RESULTS = {"touchdown", "field goal"}
# ESPN play types that are not snaps: dropped from the chart
_EXCLUDED = ("timeout", "end period", "end of period", "two-minute", "two minute", "end of game",
             "end of half", "end of quarter", "coin toss")
LIVE_NOTE = ("Live drives come from ESPN drives.previous plus drives.current. drives.current has not "
             "been checked against a real live payload yet.")


def _num(value) -> Optional[float]:
    """Finite number or None. nan/inf (also as strings) and garbage become None, with a warning."""
    if isinstance(value, bool):
        return None
    n: Optional[float] = None
    if isinstance(value, (int, float)):
        n = value
    elif isinstance(value, str):
        try:
            n = float(value)
        except ValueError:
            return None
    else:
        return None
    if isinstance(n, float) and not math.isfinite(n):
        logger.warning("drive chart: dropping a non-finite numeric field from the ESPN payload")
        return None
    return n


def _int(value) -> Optional[int]:
    n = _num(value)
    if n is None:
        return None
    try:
        return int(n)
    except (OverflowError, ValueError):
        return None


def _abbr(team: Any) -> Optional[str]:
    """Team abbreviation as a string, or None for anything else (ESPN is untrusted)."""
    value = team.get("abbreviation") if isinstance(team, dict) else None
    return value if isinstance(value, str) else None


def map_stored_play_type(play_type: Optional[str]) -> str:
    t = (play_type or "").lower()
    if t in ("pass", "run", "punt", "field_goal", "kickoff"):
        return t
    if t == "no_play":
        return "penalty"
    return "other"


def map_espn_play_type(text: Optional[str]) -> Optional[str]:
    """Closed-set mapping; None means the play is not a snap and is excluded."""
    t = (text or "").lower()
    if any(x in t for x in _EXCLUDED):
        return None
    if "penalty" in t:
        return "penalty"
    if "pass" in t or "sack" in t or "interception" in t:
        return "pass"
    if "rush" in t:
        return "run"
    if "punt" in t:
        return "punt"
    if "field goal" in t:
        return "field_goal"
    if "kickoff" in t:
        return "kickoff"
    return "other"


# --------------------------------------------------------------------------- stored plays

def _stored_end_yardline(plays, result: Optional[str] = None) -> Optional[float]:
    """Yards to the opponent end zone where the drive ended (0 = goal line).

    0 for an offensive scoring touchdown; else last play yardline_100 minus yards_gained (the last
    snap start when yards are null), clamped to 0..100. Kicks and turnover returns end at the last
    snap line, not the return spot. "Opp touchdown" is not an offensive score.
    """
    if not plays:
        return None
    if (result or "").lower() == "touchdown":
        return 0.0
    last = plays[-1]
    start = getattr(last, "yardline_100", None)
    if start is None:
        return None
    gained = getattr(last, "yards_gained", None)
    end = start - gained if gained is not None else start
    return float(min(100.0, max(0.0, end)))


def _quarter_clock(qtr, game_seconds_remaining) -> Optional[str]:
    """m:ss left in the quarter for regulation quarters 1-4, else None."""
    if isinstance(qtr, bool) or not isinstance(qtr, int) or not 1 <= qtr <= 4:
        return None
    gsr = _num(game_seconds_remaining)
    if gsr is None:
        return None
    secs = int(gsr - 900 * (4 - qtr))
    if not 0 <= secs <= 900:
        return None
    return f"{secs // 60}:{secs % 60:02d}"


def drives_from_plays(rows) -> tuple[list[dict], int]:
    """rows: NflversePlay-like objects. Returns (drives, unassigned_plays)."""
    ordered = sorted(rows, key=lambda r: r.play_id)
    groups: dict[int, list] = {}
    unassigned = 0
    for r in ordered:
        if r.fixed_drive is None:
            unassigned += 1
            continue
        groups.setdefault(r.fixed_drive, []).append(r)
    drives = []
    for drive_no in sorted(groups):
        plays = groups[drive_no]
        first = plays[0]
        yards = [p.yards_gained for p in plays if p.yards_gained is not None]
        result = next((p.fixed_drive_result for p in reversed(plays) if p.fixed_drive_result), None)
        scores = (result or "").lower() in SCORING_RESULTS
        # A defensive touchdown (pick six, fumble return) carries the touchdown flag but is not an
        # offensive score for this drive: the result is "Opp touchdown".
        opp_td = (result or "").lower() == "opp touchdown"
        plays_out = [{
            "seq": p.play_id,
            "play_type": map_stored_play_type(p.play_type),
            "yards": p.yards_gained,
            "start_yardline_100": p.yardline_100,
            "down": p.down,
            "distance": p.ydstogo,
            "qtr": p.qtr,
            "is_penalty": (p.play_type or "").lower() == "no_play",
            "is_turnover": bool(p.interception) or bool(p.fumble_lost),
            "scoring_play": bool(p.touchdown) and not opp_td,
        } for p in plays]
        if scores and plays_out and not any(x["scoring_play"] for x in plays_out):
            # A made field goal has no touchdown flag: the drive's last snap is the scoring play.
            plays_out[-1]["scoring_play"] = True
        drives.append({
            "drive_id": str(drive_no),
            "team": normalise_abbr(first.posteam) if first.posteam else None,
            "start_yardline_100": first.yardline_100,
            "start_qtr": first.qtr,
            "result": result,
            "plays_n": len(plays),
            "yards": sum(yards) if yards else None,
            "is_score": scores,
            "plays": plays_out,
            "end_yardline_100": _stored_end_yardline(plays, result),
            "start_clock": _quarter_clock(first.qtr, getattr(first, "game_seconds_remaining", None)),
        })
    return drives, unassigned


# --------------------------------------------------------------------------- ESPN summary

def _clock_text(clock: Any) -> Optional[str]:
    """ESPN clock as text: displayValue of a clock dict, or a plain string. Anything else is None."""
    if isinstance(clock, dict):
        clock = clock.get("displayValue")
    return clock if isinstance(clock, str) and clock else None


def _yardline(value) -> Optional[int]:
    """ESPN yards-to-end-zone clamped to the 0..100 field range (untrusted input)."""
    n = _int(value)
    return None if n is None else min(100, max(0, n))


def _espn_play(play: Any) -> Optional[dict]:
    if not isinstance(play, dict):
        return None
    ptype = map_espn_play_type((play.get("type") or {}).get("text") if isinstance(play.get("type"), dict) else None)
    if ptype is None:
        return None
    start = play.get("start") if isinstance(play.get("start"), dict) else {}
    end = play.get("end") if isinstance(play.get("end"), dict) else {}
    period = play.get("period") if isinstance(play.get("period"), dict) else {}
    return {
        "seq": _int(play.get("sequenceNumber")),
        "play_type": ptype,
        "yards": _int(play.get("statYardage")),
        "start_yardline_100": _yardline(start.get("yardsToEndzone")),
        "end_yardline_100": _yardline(end.get("yardsToEndzone")),
        "start_clock": _clock_text(play.get("clock")) or _clock_text(start.get("clock")),
        "down": _int(start.get("down")),
        "distance": _int(start.get("distance")),
        "qtr": _int(period.get("number")),
        "is_penalty": bool(play.get("isPenalty")),
        "is_turnover": bool(play.get("isTurnover")),
        "scoring_play": bool(play.get("scoringPlay")),
    }


def _espn_drive(drive: Any) -> Optional[tuple[dict, int]]:
    if not isinstance(drive, dict):
        return None
    raw_plays = drive.get("plays") if isinstance(drive.get("plays"), list) else []
    plays = []
    for x in raw_plays:
        try:
            parsed = _espn_play(x)
        except Exception:  # one bad play is skipped, never the whole chart
            logger.warning("drive chart: skipping an unparseable ESPN play", exc_info=True)
            continue
        if parsed is not None:
            plays.append(parsed)
    team = drive.get("team") if isinstance(drive.get("team"), dict) else {}
    start = drive.get("start") if isinstance(drive.get("start"), dict) else {}
    start_period = start.get("period") if isinstance(start.get("period"), dict) else {}
    n = _int(drive.get("offensivePlays"))
    result = drive.get("displayResult") or drive.get("result")
    end_yl = next((p["end_yardline_100"] for p in reversed(plays) if p["end_yardline_100"] is not None), None)
    clock = next((p["start_clock"] for p in plays if p["start_clock"] is not None), None)
    if clock is None:
        clock = _clock_text(start.get("clock"))
    first_yl = plays[0]["start_yardline_100"] if plays else None
    return ({
        "drive_id": str(drive["id"]) if drive.get("id") is not None else None,
        "team": _abbr(team),
        "start_yardline_100": first_yl,
        "start_qtr": _int(start_period.get("number")) or (plays[0]["qtr"] if plays else None),
        "result": result if isinstance(result, str) else None,
        "plays_n": n if n is not None else len(plays),
        "yards": _int(drive.get("yards")),
        "is_score": bool(drive.get("isScore")),
        "plays": plays,
        "end_yardline_100": end_yl,
        "start_clock": clock,
    }, len(raw_plays))


def drives_from_espn_summary(summary: dict) -> tuple[list[dict], int]:
    """Returns (drives, source_plays): source_plays counts every ESPN play before exclusions."""
    block = summary.get("drives") if isinstance(summary, dict) and isinstance(summary.get("drives"), dict) else {}
    items = list(block.get("previous") or []) if isinstance(block.get("previous"), list) else []
    current = block.get("current")
    if isinstance(current, dict) and current:
        items.append(current)
    out, source_plays = [], 0
    for item in items:
        try:
            parsed = _espn_drive(item)
        except Exception:  # one bad drive is skipped, never the whole chart
            logger.warning("drive chart: skipping an unparseable ESPN drive", exc_info=True)
            continue
        if parsed is None:
            continue
        drive, n_raw = parsed
        out.append(drive)
        source_plays += n_raw
    return out, source_plays


def _espn_teams(summary: dict) -> dict:
    try:
        comps = summary["header"]["competitions"][0]["competitors"]
    except (KeyError, IndexError, TypeError):
        return {"home": None, "away": None}
    teams = {"home": None, "away": None}
    for c in comps if isinstance(comps, list) else []:
        if isinstance(c, dict) and c.get("homeAway") in teams and isinstance(c.get("team"), dict):
            teams[c["homeAway"]] = _abbr(c["team"])
    return teams


def _espn_state(summary: Any) -> Optional[str]:
    """ESPN header status state ('pre' / 'in' / 'post'), or None when the summary has none."""
    try:
        state = summary["header"]["competitions"][0]["status"]["type"]["state"]
    except (KeyError, IndexError, TypeError):
        return None
    return state if state in ("pre", "in", "post") else None


def _as_utc(value: Any) -> Optional[datetime]:
    """Stored game_date (naive values are UTC) as an aware datetime; anything else is None."""
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


# --------------------------------------------------------------------------- builder

class NotFound(Exception):
    pass


def _stored_plays(db: Session, nfl_game_id: Optional[str]):
    if not nfl_game_id:
        return []
    return list(db.execute(select(NflversePlay).where(NflversePlay.game_id == nfl_game_id)
                           .order_by(NflversePlay.play_id)).scalars())


def _payload(espn_game_id, source, live, teams, drives, plays_total, note, extra=None) -> dict:
    totals = {"drives": len(drives), "plays": sum(len(d["plays"]) for d in drives),
              "unassigned_plays": 0, "source_plays": plays_total}
    totals.update(extra or {})
    return {"espn_game_id": espn_game_id, "source": source, "live": live,
            "live_verified": False if live else True, "teams": teams, "drives": drives,
            "totals": totals, "source_note": note}


def _plan(db: Session, espn_game_id: str) -> tuple:
    """All blocking DB work. Returns ("done", payload, max_age) or ("fetch", source, live, teams, note, max_age)."""
    game = db.execute(select(Game).where(Game.espn_id == espn_game_id, Game.sport == "nfl")).scalar_one_or_none()
    nfl_id = identity.nfl_game_for_espn(db, espn_game_id)
    nv = None
    if nfl_id is None:
        nv = db.execute(select(NflverseGame).where(NflverseGame.espn == espn_game_id)).scalars().first()
        nfl_id = nv.game_id if nv else None
    else:
        nv = db.get(NflverseGame, nfl_id)
    if game is None and nfl_id is None:
        raise NotFound(espn_game_id)

    if game is not None:
        teams = {"home": game.home_team_abbr, "away": game.away_team_abbr}
    else:
        teams = {"home": normalise_abbr(nv.home_team) if nv and nv.home_team else None,
                 "away": normalise_abbr(nv.away_team) if nv and nv.away_team else None}

    state = game.state if game is not None else "post"
    if state == "pre":
        kickoff = _as_utc(game.game_date) if game is not None else None
        if kickoff is None or kickoff > datetime.now(timezone.utc):
            return ("done", _payload(espn_game_id, "stored", False, teams, [], 0, None), 300)
        # Kickoff has passed but the stored state was never updated (the local state job was not
        # running): ESPN's own status decides live / final / not started.
        return ("fetch", "espn", None, teams, LIVE_NOTE, 15)
    if state == "in":
        # The stored "in" can also be stale after the final whistle: ESPN's status decides.
        return ("fetch", "espn", None, teams, LIVE_NOTE, 15)

    rows = _stored_plays(db, nfl_id)
    if rows:
        drives, unassigned = drives_from_plays(rows)
        return ("done", _payload(espn_game_id, "stored", False, teams, drives, len(rows), None,
                                 {"unassigned_plays": unassigned}), 300)
    return ("fetch", "espn", False, teams,
            "Stored nflverse plays are not imported for this game yet; drives come from ESPN.", 300)


async def build_drive_chart(db: Session, espn_game_id: str,
                            summary_fetch: Callable[[str], Awaitable[dict]]) -> tuple[dict, int]:
    """Returns (payload, max_age). Raises NotFound for unknown games. summary_fetch errors propagate.

    The blocking SQLAlchemy work runs in the threadpool, never on the event loop; only the ESPN
    fetch is awaited on the loop.
    """
    plan = await run_in_threadpool(_plan, db, espn_game_id)
    if plan[0] == "done":
        return plan[1], plan[2]
    _, source, live, teams, note, max_age = plan
    summary = await summary_fetch(espn_game_id)
    if live is None:
        espn_state = _espn_state(summary)
        if espn_state == "pre":
            return _payload(espn_game_id, "stored", False, teams, [], 0, None), 60
        if espn_state == "post":
            live, note, max_age = False, None, 300
        else:  # "in", or a summary without a readable status: keep the live behaviour
            live = True
    drives, raw_n = drives_from_espn_summary(summary)
    t = _espn_teams(summary)
    teams = {k: t[k] or teams[k] for k in teams}
    return _payload(espn_game_id, source, live, teams, drives, raw_n, note), max_age
