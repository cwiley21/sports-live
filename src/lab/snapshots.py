"""Scheduled snapshots that make odds and availability history accrue on their own (Phase 15).

Two jobs live here, both NFL only (R-14):

* `snapshot_nfl_odds` stores game odds for upcoming games into `game_odds` (current row) and
  `game_odds_history` (append-only). Upcoming games and team names come from our own nflverse
  schedule rows, never from ESPN (Phase 30). Without it the history table stays empty unless a user happens
  to open a game page, and an opening line (the first price ever seen) cannot exist.
* `snapshot_player_status` copies injury / roster status into `player_status_snapshots` at fixed
  marks before kickoff (T-24h, T-3h), insert-only (D-05).

The WHEN rules are pure functions or plain arithmetic and the network is injected, so tests never
touch The Odds API. Single-run safety across API workers is NOT done here: 13.1's advisory
lock (`src/jobs/leader.py`, `try_job_lock`) already provides it and `main.py` reaches it by
registering these jobs through `_gated`.

Database rule (13.1): sessions here are short. No transaction is ever held across a network call;
a Session is opened to read candidates, closed, the network calls run with nothing open, and each
result is written in its own short session (the server kills transactions idle for more than 60 s).

This module must not import `main` (the app imports this module, not the other way round).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Iterable, Mapping, MutableMapping, Optional, Sequence

from sqlalchemy import DateTime, String, func, literal, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.config import settings
from src.core.odds_history import record_game_odds_snapshot, record_prop_snapshots
from src.models import (
    Game, GameOdds, GameOddsHistory, LabPropWindow, NflverseGame, Player, PlayerStatus,
    PlayerStatusSnapshot,
)
from src.nflverse.teams import NFL_TEAM_ESPN_ID, TEAM_INFO, normalise_abbr

logger = logging.getLogger(__name__)

SPORT = "nfl"

# A status mark taken late must still precede the live writer's as_of (kickoff - 60 min), so the
# smallest mark stops being "due" 75 minutes before kickoff (15 minutes of slack).
SMALLEST_MARK_FLOOR_MINUTES = 75

_PAYLOAD_FIELDS = (
    "home_ml_odds", "away_ml_odds", "home_ml_prob", "away_ml_prob", "spread", "spread_odds",
    "spread_away_odds", "total", "over_odds", "under_odds", "source",
)

# game espn_id -> time of our last ATTEMPT (successful or not) in this process. A game that has no
# price posted yet (books publish a week's lines mid-week) never gets a GameOdds row, so without
# this it would look "never snapshotted" and be refetched on every 30-minute tick. Process memory
# is enough: the job is leader-gated, and a restart costs at most one extra call.
_ATTEMPTS: dict[str, datetime] = {}


def reset_attempts() -> None:
    _ATTEMPTS.clear()


# --------------------------------------------------------------------------------------------
# Time helpers. Database columns here are naive UTC; the rules below compare aware UTC.
# --------------------------------------------------------------------------------------------

def _utc(value: Optional[datetime]) -> Optional[datetime]:
    """Aware UTC for a naive (assumed UTC) or aware datetime; None stays None."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _naive_utc(value: datetime) -> datetime:
    return _utc(value).replace(tzinfo=None)


def _utcnow_naive() -> datetime:
    """Fetch-time clock for GameOdds.fetched_at (naive UTC, like the column). Tests replace it."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def parse_marks(csv: str) -> tuple[int, ...]:
    """'180,60' -> (180, 60): positive whole minutes, largest first, duplicates and junk dropped."""
    marks: set[int] = set()
    for part in str(csv or "").split(","):
        part = part.strip()
        if part.isdigit() and int(part) > 0:
            marks.add(int(part))
    return tuple(sorted(marks, reverse=True))


def status_label(minutes: int) -> str:
    """1440 -> 'T-24h', 180 -> 'T-3h', 90 -> 'T-90m' (the column is 12 characters wide)."""
    return f"T-{minutes // 60}h" if minutes % 60 == 0 else f"T-{minutes}m"


# --------------------------------------------------------------------------------------------
# Odds: the pure schedule rule
# --------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class SnapshotGame:
    """The three fields the rule needs (kickoff is naive UTC) plus nflverse team codes."""
    espn_id: str
    state: Optional[str]
    game_date: Optional[datetime]
    home_team: Optional[str] = None
    away_team: Optional[str] = None
    start_time: Optional[str] = None


def due_odds_snapshots(
    games: Iterable[Any],
    last_snapshot_at: Mapping[str, Optional[datetime]],
    now: datetime,
    *,
    interval_minutes: int,
    marks_minutes: Sequence[int],
    horizon_days: int,
) -> list[Any]:
    """Return the games whose odds should be fetched now, nearest kickoff first.

    A game (anything with `espn_id`, `state`, `game_date`) is a candidate when its state is 'pre'
    and its kickoff lies in the future and within `horizon_days`. A candidate is DUE when:

      (a) it has no snapshot yet; or
      (b) its last snapshot is at least `interval_minutes` old; or
      (c) a near-kickoff mark (for example T-180 or T-60 minutes) has been crossed since its last
          snapshot, i.e. `kickoff - mark <= now` and the last snapshot is older than that instant.
          Because this compares instants instead of looking for "now is near a mark", a skipped
          tick (restart, leader failover) still captures the mark on the next run, exactly once.

    `last_snapshot_at[game_id]` must be the LATER of the game's `GameOdds.fetched_at` and its newest
    `game_odds_history.fetched_at`, never the history row alone. History is deduplicated by content
    hash, so for a stable line its newest row keeps getting older although we keep fetching; a
    history-only rule would refetch that game on every tick and burn Odds API credits.
    `GameOdds.fetched_at` advances on every successful fetch (see `snapshot_nfl_odds`).

    The result is ordered by kickoff ascending so a per-run call cap can never starve the games
    closest to kickoff. Naive datetimes are read as UTC.
    """
    now_u = _utc(now)
    horizon_end = now_u + timedelta(days=horizon_days)
    interval = timedelta(minutes=interval_minutes)
    marks = [timedelta(minutes=m) for m in marks_minutes]
    due: list[tuple[datetime, str, Any]] = []
    for game in games:
        if game.state != "pre":
            continue
        kickoff = _utc(game.game_date)
        if kickoff is None or kickoff <= now_u or kickoff > horizon_end:
            continue
        last = _utc(last_snapshot_at.get(game.espn_id))
        if last is None:
            is_due = True
        elif now_u - last >= interval:
            is_due = True
        else:
            is_due = any(kickoff - m <= now_u and last < kickoff - m for m in marks)
        if is_due:
            due.append((kickoff, str(game.espn_id), game))
    due.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in due]


# --------------------------------------------------------------------------------------------
# Odds: the writer
# --------------------------------------------------------------------------------------------

def _load_candidates(session_factory, now_u: datetime, horizon_days: int):
    """Short read transaction: upcoming nflverse games plus each game's last snapshot instant."""
    db = session_factory()
    try:
        rows = db.execute(
            select(NflverseGame.espn, NflverseGame.kickoff_utc, NflverseGame.home_team,
                   NflverseGame.away_team)
            .where(NflverseGame.espn.is_not(None), NflverseGame.home_score.is_(None),
                   NflverseGame.kickoff_utc.is_not(None),
                   NflverseGame.kickoff_utc > now_u, NflverseGame.kickoff_utc <= now_u
                   + timedelta(days=horizon_days))
        ).all()
        games = []
        for espn, kickoff, home, away in rows:
            kick_u = _utc(kickoff)
            games.append(SnapshotGame(
                str(espn), "pre", _naive_utc(kick_u), home, away,
                kick_u.strftime("%Y-%m-%dT%H:%M:%SZ")))
        ids = [g.espn_id for g in games]
        last: dict[str, Optional[datetime]] = {}
        if ids:
            current = db.execute(
                select(GameOdds.game_id, GameOdds.fetched_at)
                .where(GameOdds.sport == SPORT, GameOdds.game_id.in_(ids))
            ).all()
            history = db.execute(
                select(GameOddsHistory.game_id, func.max(GameOddsHistory.fetched_at))
                .where(GameOddsHistory.sport == SPORT, GameOddsHistory.game_id.in_(ids))
                .group_by(GameOddsHistory.game_id)
            ).all()
            for game_id, fetched_at in list(current) + list(history):
                seen = _utc(fetched_at)
                if seen is not None and (last.get(game_id) is None or seen > last[game_id]):
                    last[game_id] = seen
        return games, last
    finally:
        db.close()


def _store_payload(session_factory, game_id: str, payload: Mapping[str, Any]) -> bool:
    """Upsert the current GameOdds row and append history. True when a history row was written.

    `GameOdds.fetched_at` is set on EVERY successful fetch, even when the content-hash dedupe
    writes no history row. It is the freshness signal for the plan 10 live writer and the
    "last snapshot" input of the schedule rule above.
    """
    db = session_factory()
    try:
        record = (db.query(GameOdds)
                  .filter(GameOdds.game_id == game_id, GameOdds.sport == SPORT).first())
        if record is None:
            record = GameOdds(game_id=game_id, sport=SPORT)
            db.add(record)
        for field in _PAYLOAD_FIELDS:
            setattr(record, field, payload.get(field))
        record.fetched_at = _utcnow_naive()
        db.flush()
        written = record_game_odds_snapshot(db, record)
        db.commit()
        return bool(written)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _full_name(code: Optional[str]) -> str:
    """Odds API team name for an nflverse code; ValueError when the code is unknown."""
    try:
        return TEAM_INFO[NFL_TEAM_ESPN_ID[normalise_abbr(code or "")]]["name"]
    except KeyError:
        raise ValueError("unknown team code") from None


async def snapshot_nfl_odds(
    session_factory: Callable[[], Any],
    fetch_odds: Callable[..., Awaitable[Optional[dict]]],
    now: datetime,
    *,
    attempts: Optional[MutableMapping[str, datetime]] = None,
) -> dict:
    """Fetch and store odds for every due upcoming NFL game, capped per run.

    Candidates and full team names come from nflverse schedule rows. `fetch_odds(home, away, 'nfl',
    start_time=..., force_refresh=...)` returns the odds payload (None when there is no key or no
    matching event); it is injected and main.py passes the real one.

    Credit protection (The Odds API bills per request, and ONE request returns the whole league):
    the first successful fetch of a run passes `force_refresh=True` (a truly fresh league payload);
    later games in the same run pass `force_refresh=False`, so they are served from that payload
    (cached for `odds_fetch_cache_ttl_seconds`) instead of paying for one request per game.

    Returns counts: due (before the cap), attempted, fetched, written (new history rows),
    skipped_no_key, no_odds (key set but no price for the game), failed.
    """
    attempts = _ATTEMPTS if attempts is None else attempts
    now_u = _utc(now)
    counts = {"due": 0, "attempted": 0, "fetched": 0, "written": 0,
              "skipped_no_key": 0, "no_odds": 0, "failed": 0}
    if not settings.lab_odds_snapshot_enabled:
        return counts

    games, last = _load_candidates(session_factory, now_u, settings.lab_odds_snapshot_horizon_days)
    for game in games:  # a recent attempt (even a fruitless one) counts as a snapshot attempt
        attempted_at = attempts.get(game.espn_id)
        if attempted_at is not None and (last.get(game.espn_id) is None
                                         or attempted_at > last[game.espn_id]):
            last[game.espn_id] = attempted_at
    due = due_odds_snapshots(
        games, last, now_u,
        interval_minutes=settings.lab_odds_snapshot_interval_minutes,
        marks_minutes=parse_marks(settings.lab_odds_snapshot_near_kickoff_marks_minutes),
        horizon_days=settings.lab_odds_snapshot_horizon_days,
    )
    counts["due"] = len(due)
    batch = due[:max(int(settings.lab_odds_snapshot_max_calls_per_run), 0)]

    league_fresh = False
    for index, game in enumerate(batch):
        counts["attempted"] += 1
        attempts[game.espn_id] = now_u
        try:
            home = _full_name(game.home_team)
            away = _full_name(game.away_team)
            payload = await fetch_odds(home, away, SPORT, start_time=game.start_time,
                                       force_refresh=not league_fresh)
        except Exception as exc:
            # Class name only: exception text can carry a request URL with the API key.
            counts["failed"] += 1
            logger.warning("lab odds snapshot: fetch failed for game %s (%s)", game.espn_id,
                           type(exc).__name__)
            continue
        if payload is None:
            if not settings.odds_api_key:
                counts["skipped_no_key"] += len(batch) - index
                break  # no key means every remaining game would be None too
            counts["no_odds"] += 1
            continue
        if payload.get("is_stale"):
            counts["failed"] += 1  # a last-known-good copy is not a new observation
            continue
        league_fresh = True
        try:
            wrote = _store_payload(session_factory, game.espn_id, payload)
        except Exception as exc:
            counts["failed"] += 1
            logger.warning("lab odds snapshot: store failed for game %s (%s)", game.espn_id,
                           type(exc).__name__)
            continue
        counts["fetched"] += 1
        counts["written"] += int(wrote)

    logger.info("lab odds snapshot: %s", counts)
    return counts


# --------------------------------------------------------------------------------------------
# Player status snapshots
# --------------------------------------------------------------------------------------------

def _status_windows(marks: Sequence[int]) -> list[tuple[str, int, int]]:
    """(label, mark, lower_bound) per mark, in minutes before kickoff.

    A mark is due while `lower_bound < kickoff - now <= mark`; the lower bound is the next smaller
    mark, or 75 minutes for the smallest mark. With marks 1440 and 180: 'T-24h' while
    180 < kickoff - now <= 1440 and 'T-3h' while 75 < kickoff - now <= 180.
    """
    ordered = sorted(marks, reverse=True)
    windows = []
    for i, mark in enumerate(ordered):
        if i + 1 < len(ordered):
            lower = ordered[i + 1]
        else:
            lower = SMALLEST_MARK_FLOOR_MINUTES if SMALLEST_MARK_FLOOR_MINUTES < mark else 0
        windows.append((status_label(mark), mark, lower))
    return windows


def snapshot_player_status(session_factory: Callable[[], Any], now: datetime) -> int:
    """Copy availability into player_status_snapshots for every status mark that is due. Returns rows.

    Mark-crossed rule (replaces any plus-or-minus window): a mark is due for a game when no row
    exists yet for (game, label) AND `lower_bound < kickoff - now <= mark`. A missed tick (restart,
    leader failover) therefore still captures the mark once; a capture that would land below the
    lower bound writes nothing, so it can never follow the live writer's as_of (T-60).

    For each due (game, label) EVERY `Player` whose `current_team_abbr` is the home or away team is
    copied, not only injured ones, so a later "this player was not listed" is distinguishable from
    "this player was not captured". `Player LEFT JOIN PlayerStatus`: a player without a status row is
    stored with injury_status, injury_detail, roster_status and source_updated_at all NULL; they are
    never defaulted to 'active', which would invent a status. Insert is idempotent per mark
    (`ON CONFLICT (label, game_id, player_id) DO NOTHING`) and the table is insert-only by trigger.

    The stored game_id is the ESPN id (`Game.espn_id`), the one lab table that keeps ESPN ids; join
    to nflverse through `nflverse_games.espn`.
    """
    windows = _status_windows(parse_marks(settings.lab_status_snapshot_marks_minutes))
    if not windows:
        return 0
    now_u = _utc(now)
    horizon = timedelta(minutes=max(mark for _, mark, _ in windows))
    inserted_total = 0
    db = session_factory()
    try:
        games = db.execute(
            select(Game.espn_id, Game.home_team_abbr, Game.away_team_abbr, Game.game_date)
            .where(Game.sport == SPORT, Game.state == "pre", Game.game_date > _naive_utc(now_u),
                   Game.game_date <= _naive_utc(now_u + horizon))
        ).all()
        if not games:
            return 0
        existing = {
            (r[0], r[1]) for r in db.execute(
                select(PlayerStatusSnapshot.game_id, PlayerStatusSnapshot.label)
                .where(PlayerStatusSnapshot.game_id.in_([g[0] for g in games]))
                .distinct()
            ).all()
        }
        db.rollback()  # end the read transaction; the inserts below open their own
        for espn_id, home, away, game_date in games:
            if not home or not away:
                continue
            ahead = _utc(game_date) - now_u
            for label, mark, lower in windows:
                if (espn_id, label) in existing:
                    continue
                if not (timedelta(minutes=lower) < ahead <= timedelta(minutes=mark)):
                    continue
                inserted = _insert_status_rows(db, espn_id, label, home, away, now_u)
                db.commit()
                inserted_total += inserted
                logger.info("lab status snapshot: game %s %s rows=%d", espn_id, label, inserted)
        return inserted_total
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _insert_status_rows(db, espn_id: str, label: str, home: str, away: str, now_u: datetime) -> int:
    source = (
        select(
            literal(now_u, DateTime(timezone=True)),
            literal(label, String(12)),
            literal(espn_id, String(50)),
            Player.id,
            PlayerStatus.injury_status,
            PlayerStatus.injury_detail,
            PlayerStatus.roster_status,
            # PlayerStatus.updated_at is naive UTC; make it a timestamptz, NULL stays NULL.
            func.timezone("UTC", PlayerStatus.updated_at),
            # Copied now so a feature never rebuilds a past roster from today's players table (15.1-14).
            Player.current_team_abbr,
            Player.position_abbr,
        )
        .select_from(Player)
        .outerjoin(PlayerStatus, PlayerStatus.player_id == Player.id)
        .where(Player.sport == SPORT, Player.current_team_abbr.in_([home, away]))
    )
    stmt = pg_insert(PlayerStatusSnapshot).from_select(
        ["snapshot_at", "label", "game_id", "player_id", "injury_status", "injury_detail",
         "roster_status", "source_updated_at", "team_abbr", "position_abbr"],
        source,
    ).on_conflict_do_nothing(index_elements=["label", "game_id", "player_id"])
    return max(db.execute(stmt).rowcount or 0, 0)


# --------------------------------------------------------------------------------------------
# Player-prop snapshots (15.1-17): opening, T-24h, T-2h and closing, once each per game
# --------------------------------------------------------------------------------------------

PROP_OPEN_LABEL = "open"
PROP_FAILURE_STREAK = 3


def prop_closing_label(marks_minutes: Sequence[int]) -> Optional[str]:
    """The closing window is the smallest configured mark (10 minutes by default)."""
    marks = sorted(int(m) for m in marks_minutes if int(m) > 0)
    return status_label(marks[0]) if marks else None


def due_prop_windows(
    games: Iterable[Any],
    captured: Mapping[str, Iterable[str]],
    now: datetime,
    marks_minutes: Sequence[int],
    horizon_days: int,
) -> list[tuple[Any, str]]:
    """(game, label) pairs to capture now, ordered by tip-off then game id.

    "open" is due for any pre game inside the horizon with no open row. A mark label is due while
    lower_bound < tip_off - now <= mark (lower bound = next smaller mark, 0 for the smallest), so a
    skipped tick still captures it once, and never after its window has closed.
    """
    now_u = _utc(now)
    marks = sorted({int(m) for m in marks_minutes if int(m) > 0}, reverse=True)
    out: list[tuple[datetime, str, Any, str]] = []
    for game in games:
        tip = _utc(game.game_date)
        if game.state != "pre" or tip is None:
            continue
        until = tip - now_u
        if until <= timedelta(0) or until > timedelta(days=horizon_days):
            continue
        have = set(captured.get(game.espn_id, ()))
        if PROP_OPEN_LABEL not in have:
            out.append((tip, game.espn_id, game, PROP_OPEN_LABEL))
        for i, mark in enumerate(marks):
            lower = marks[i + 1] if i + 1 < len(marks) else 0
            label = status_label(mark)
            if label not in have and timedelta(minutes=lower) < until <= timedelta(minutes=mark):
                out.append((tip, game.espn_id, game, label))
    out.sort(key=lambda r: (r[0], r[1]))
    return [(g, label) for _, _, g, label in out]


def _load_prop_candidates(session_factory, sport: str, now_u: datetime, horizon_days: int):
    """Short read: upcoming games of one sport plus the labels already captured for them."""
    db = session_factory()
    try:
        lo = _naive_utc(now_u)
        hi = _naive_utc(now_u + timedelta(days=horizon_days))
        rows = db.execute(
            select(Game.espn_id, Game.state, Game.game_date)
            .where(Game.sport == sport, Game.state == "pre", Game.game_date > lo, Game.game_date <= hi)
        ).all()
        games = [SnapshotGame(str(r[0]), r[1], r[2]) for r in rows]
        captured: dict[str, set[str]] = {}
        ids = [g.espn_id for g in games]
        if ids:
            for game_id, label in db.execute(
                select(LabPropWindow.game_id, LabPropWindow.label)
                .where(LabPropWindow.sport == sport, LabPropWindow.game_id.in_(ids))
            ).all():
                captured.setdefault(game_id, set()).add(label)
        return games, captured
    finally:
        db.close()


def _store_prop_capture(session_factory, sport: str, game_id: str, labels: Sequence[str],
                        props: list, now_u: datetime) -> int:
    """One short transaction: history rows stamped at captured_at, then the ledger rows.

    The history write is strict: if it fails, the whole transaction rolls back and no ledger row is written, so
    the window is not marked captured and is retried while it is still open (insert-only either way).
    """
    db = session_factory()
    try:
        written = record_prop_snapshots(db, props, now=_naive_utc(now_u), strict=True)
        for label in labels:
            db.execute(
                pg_insert(LabPropWindow)
                .values(sport=sport, game_id=game_id, label=label, captured_at=now_u,
                        n_props=len(props))
                .on_conflict_do_nothing(index_elements=["sport", "game_id", "label"])
            )
        db.commit()
        return written
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


async def snapshot_player_props(
    session_factory: Callable[[], Any],
    fetch_props: Callable[[str, str], Awaitable[Sequence[Any]]],
    now: datetime,
    *,
    sport: str,
) -> dict:
    """Capture prop lines for every due (game, label), nearest tip-off first, within the call cap.

    `fetch_props(sport, espn_game_id)` returns PlayerProp-like objects (an empty list is a valid
    capture). One fetch serves every label due for that game. A failed fetch writes no ledger row,
    so the window is retried while it is still open. Logs carry ids and class names only.
    """
    counts = {"due": 0, "fetched": 0, "written": 0, "failed": 0, "capped": 0}
    if not settings.lab_prop_snapshot_enabled:
        return counts
    now_u = _utc(now)
    games, captured = _load_prop_candidates(
        session_factory, sport, now_u, settings.lab_odds_snapshot_horizon_days)
    due = due_prop_windows(games, captured, now_u,
                           parse_marks(settings.lab_prop_snapshot_marks_minutes),
                           settings.lab_odds_snapshot_horizon_days)
    counts["due"] = len(due)
    per_game: dict[str, list[str]] = {}
    order: list[str] = []
    for game, label in due:
        if game.espn_id not in per_game:
            per_game[game.espn_id] = []
            order.append(game.espn_id)
        per_game[game.espn_id].append(label)

    cap = max(int(settings.lab_prop_snapshot_max_calls_per_run), 0)
    streak = 0
    for index, game_id in enumerate(order):
        if index >= cap:
            counts["capped"] = len(order) - index
            break
        try:
            props = list(await fetch_props(sport, game_id) or [])
            wrote = _store_prop_capture(session_factory, sport, game_id, per_game[game_id],
                                        props, now_u)
        except Exception as exc:
            counts["failed"] += 1
            streak += 1
            logger.warning("lab prop snapshot: capture failed for game %s (%s)", game_id,
                           type(exc).__name__)
            if streak >= PROP_FAILURE_STREAK:
                logger.warning("lab prop snapshot: aborting after %d consecutive failures", streak)
                break
            continue
        streak = 0
        counts["fetched"] += 1
        counts["written"] += int(wrote)
    logger.info("lab prop snapshot %s: %s", sport, counts)
    return counts
