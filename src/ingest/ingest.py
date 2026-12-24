"""Idempotent single-game ingestion shared by the backfill CLI and the live job.

``ingest_game`` fetches an ESPN summary, parses it with the sport parser and writes the
games row, player_game_stats, team_game_stats and players in ONE transaction.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.core.resolution import is_mlb_final
from src.ingest.parse_util import fold_name
from src.ingest.sports import get_parser
from src.models import Game, Player, PlayerGameStat, PlayerStatus, TeamGameStat

logger = logging.getLogger(__name__)

TERMINAL_STATES = frozenset({"postponed", "canceled", "stale", "excluded"})
_POSTPONED = {"STATUS_POSTPONED"}
_CANCELED = {"STATUS_CANCELED", "STATUS_CANCELLED"}
_PGS_NON_STAT = frozenset({
    "id", "player_id", "game_id", "team_id", "team_abbr", "opponent_team_id", "opponent_abbr",
    "home_away", "starter", "did_not_play", "sport", "season", "season_type", "game_date", "raw_json",
})
_PGS_TYPED = frozenset(c.name for c in PlayerGameStat.__table__.columns) - _PGS_NON_STAT
_TGS_NON_STAT = frozenset({
    "id", "team_id", "team_abbr", "game_id", "opponent_team_id", "opponent_abbr", "home_away",
    "sport", "season", "season_type", "game_date", "points_for", "points_against", "raw_json",
})
_TGS_TYPED = frozenset(c.name for c in TeamGameStat.__table__.columns) - _TGS_NON_STAT


class IngestError(Exception):
    def __init__(self, espn_id: str, cause: BaseException):
        super().__init__(f"ingest of game {espn_id} failed: {cause!r}")
        self.espn_id = espn_id
        self.cause = cause


@dataclass
class IngestResult:
    """status: ingested | skipped | not_final | excluded | terminal"""
    status: str
    espn_id: str
    players: int = 0
    player_stats: int = 0
    team_stats: int = 0


def _set_nonnull(obj: Any, **fields: Any) -> None:
    for k, v in fields.items():
        if v is not None:
            setattr(obj, k, v)


def _get_game(db: Session, espn_id: str) -> Optional[Game]:
    return db.query(Game).filter(Game.espn_id == str(espn_id)).one_or_none()


def upsert_game_stub(
    db: Session, sport: str, espn_id: str, *, state=None, game_date=None, season=None,
    season_type=None, week=None, home_team_id=None, home_team_abbr=None, away_team_id=None,
    away_team_abbr=None, home_score=None, away_score=None,
) -> Game:
    """Create/refresh a games row without a box score. Never overwrites a terminal state or
    nulls a non-null column. Commits."""
    espn_id = str(espn_id)
    if season_type is not None and state not in TERMINAL_STATES:
        if not get_parser(sport).include_event(season_type, week):
            state = "excluded"
    for attempt in range(2):
        game = _get_game(db, espn_id)
        if game is None:
            game = Game(espn_id=espn_id, sport=sport)
            db.add(game)
        fields = dict(
            game_date=game_date, season=season, season_type=season_type, week=week,
            home_team_id=home_team_id, home_team_abbr=home_team_abbr, away_team_id=away_team_id,
            away_team_abbr=away_team_abbr, home_score=home_score, away_score=away_score,
        )
        if game.state not in TERMINAL_STATES:
            if state is not None and not (game.box_ingested_at is not None and state in ("pre", "in")):
                fields["state"] = state
        _set_nonnull(game, **fields)
        try:
            db.commit()
            return game
        except IntegrityError:
            db.rollback()
            if attempt:
                raise
    raise RuntimeError("unreachable")  # pragma: no cover


def is_ingest_final(sport: str, pg) -> bool:
    """Final for box-score ingest. MLB additionally requires STATUS_FINAL (not suspended)."""
    return bool(pg.state == "post" and pg.completed and (sport != "mlb" or is_mlb_final(pg.status_name)))


def mlb_suspension_observed(pg, summary: Optional[dict]) -> bool:
    if pg.status_name == "STATUS_SUSPENDED":
        return True
    try:
        st = ((summary or {}).get("header", {}).get("competitions") or [{}])[0].get("status", {}).get("type", {})
    except (AttributeError, IndexError, TypeError):
        return False
    return any("suspend" in str(st.get(k) or "").lower() for k in ("detail", "description", "shortDetail"))


def _apply_parsed_game(game: Game, pg, state: str) -> None:
    _set_nonnull(
        game, season=pg.season, season_type=pg.season_type, week=pg.week, game_date=pg.game_date,
        home_team_id=pg.home_team_id, home_team_abbr=pg.home_abbr, away_team_id=pg.away_team_id,
        away_team_abbr=pg.away_abbr, home_score=pg.home_score, away_score=pg.away_score,
        venue=pg.venue,
    )
    game.state = state
    game.completed = bool(pg.completed)


def upsert_player(db: Session, sport: str, line) -> tuple[Player, bool]:
    """Upsert by (espn_id, sport). Does not touch current_team_* for existing rows."""
    p = db.query(Player).filter(Player.espn_id == line.espn_player_id, Player.sport == sport).one_or_none()
    new = p is None
    if new:
        p = Player(espn_id=line.espn_player_id, sport=sport,
                   current_team_id=line.team_id, current_team_abbr=line.team_abbr)
        db.add(p)
    _set_nonnull(p, first_name=line.first_name, last_name=line.last_name, jersey=line.jersey,
                 headshot_url=line.headshot_url, position_abbr=line.position_abbr)
    if line.name:
        p.name = line.name
        p.search_name = fold_name(line.name)
    p.updated_at = datetime.utcnow()
    return p, new


def _insert_player_stat(db, player, game, line, pg, opp_id, opp_abbr, home_away) -> PlayerGameStat:
    row = PlayerGameStat(
        player_id=player.id, game_id=game.id, team_id=line.team_id, team_abbr=line.team_abbr,
        opponent_team_id=opp_id, opponent_abbr=opp_abbr, home_away=home_away,
        starter=line.starter, did_not_play=bool(line.did_not_play), sport=game.sport,
        season=pg.season, season_type=pg.season_type, game_date=pg.game_date, raw_json=line.raw,
    )
    for k, v in (line.typed or {}).items():
        if k in _PGS_TYPED:
            setattr(row, k, v)
    db.add(row)
    return row


def _persist_injuries(db: Session, parser, summary: dict, sport: str) -> None:
    try:
        for inj in parser.parse_summary_injuries(summary):
            p = db.query(Player).filter(Player.espn_id == inj["athlete_id"], Player.sport == sport).one_or_none()
            if p is None:
                continue
            st = db.get(PlayerStatus, p.id)
            if st is None:
                st = PlayerStatus(player_id=p.id)
                db.add(st)
            st.injury_status = inj.get("status")
            st.injury_detail = inj.get("detail")
            st.expected_return = inj.get("return_date")
            st.updated_at = datetime.utcnow()
        db.commit()
    except Exception:  # never fail ingestion on injuries
        db.rollback()
        logger.warning("injury persistence failed for sport=%s", sport, exc_info=True)


def _commit_or_skip(db: Session, result: IngestResult) -> IngestResult:
    try:
        db.commit()
        return result
    except IntegrityError:
        db.rollback()
        return IngestResult("skipped", result.espn_id)


async def ingest_game(
    db: Session, client, sport: str, espn_id: str, *, force: bool = False,
    summary: Optional[dict] = None,
) -> IngestResult:
    """Fetch (unless ``summary`` given), parse and write one game transactionally.

    Returns IngestResult(status, espn_id, players, player_stats, team_stats). Raises
    IngestError on failure (after rollback); fetch errors propagate unchanged.
    """
    espn_id = str(espn_id)
    existing = _get_game(db, espn_id)
    if existing is not None and not force:
        if existing.box_ingested_at is not None or existing.state in TERMINAL_STATES:
            return IngestResult("skipped", espn_id)

    if summary is None:
        summary = await client.get_summary(sport, espn_id)
    parser = get_parser(sport)
    try:
        pg = parser.parse_game(summary)
        league = await client.league_team_ids(sport)
        game = _get_game(db, espn_id)
        if game is None:
            game = Game(espn_id=espn_id, sport=sport)
            db.add(game)

        if not parser.include_event(pg.season_type, pg.week):
            _apply_parsed_game(game, pg, "excluded")
            game.box_ingested_at = None
            return _commit_or_skip(db, IngestResult("excluded", espn_id))
        if sport == "mlb":
            if pg.home_team_id not in league or pg.away_team_id not in league:
                _apply_parsed_game(game, pg, "excluded")  # e.g. All-Star Game (AL/NL ids)
                game.box_ingested_at = None
                return _commit_or_skip(db, IngestResult("excluded", espn_id))
            if mlb_suspension_observed(pg, summary):
                game.was_suspended = 1  # sticky: never cleared
        if pg.status_name in _POSTPONED or pg.status_name in _CANCELED:
            _apply_parsed_game(game, pg, "postponed" if pg.status_name in _POSTPONED else "canceled")
            return _commit_or_skip(db, IngestResult("terminal", espn_id))
        if not is_ingest_final(sport, pg):
            _apply_parsed_game(game, pg, pg.state)
            game.box_ingested_at = None
            return _commit_or_skip(db, IngestResult("not_final", espn_id))

        _apply_parsed_game(game, pg, pg.state)
        db.flush()
        if force:
            db.query(PlayerGameStat).filter(PlayerGameStat.game_id == game.id).delete(synchronize_session="fetch")
            db.query(TeamGameStat).filter(TeamGameStat.game_id == game.id).delete(synchronize_session="fetch")
            db.flush()

        sides = {
            pg.home_team_id: ("home", pg.away_team_id, pg.away_abbr),
            pg.away_team_id: ("away", pg.home_team_id, pg.home_abbr),
        }
        n_players = n_pstats = n_tstats = 0
        seen: set[str] = set()
        for line in parser.parse_boxscore_players(summary):
            if line.team_id not in league or line.team_id not in sides:
                continue
            if not line.typed and not line.did_not_play:
                continue
            if line.espn_player_id in seen:
                continue
            seen.add(line.espn_player_id)
            player, new = upsert_player(db, sport, line)
            db.flush()
            n_players += int(new)
            home_away, opp_id, opp_abbr = sides[line.team_id]
            _insert_player_stat(db, player, game, line, pg, opp_id, opp_abbr, home_away)
            n_pstats += 1
        db.flush()

        for tl in parser.parse_team_stats(summary):
            if tl.team_id not in league or tl.team_id not in sides:
                continue
            home_away, opp_id, opp_abbr = sides[tl.team_id]
            own_score = pg.home_score if home_away == "home" else pg.away_score
            opp_score = pg.away_score if home_away == "home" else pg.home_score
            row = TeamGameStat(
                team_id=tl.team_id, team_abbr=tl.team_abbr, game_id=game.id,
                opponent_team_id=opp_id, opponent_abbr=opp_abbr, home_away=home_away,
                sport=sport, season=pg.season, season_type=pg.season_type, game_date=pg.game_date,
                points_for=tl.points_for if tl.points_for is not None else own_score,
                points_against=tl.points_against if tl.points_against is not None else opp_score,
                raw_json=tl.raw,
            )
            for k, v in (tl.typed or {}).items():
                if k in _TGS_TYPED:
                    setattr(row, k, v)
            db.add(row)
            n_tstats += 1

        game.box_ingested_at = datetime.utcnow()
        res = _commit_or_skip(db, IngestResult("ingested", espn_id, n_players, n_pstats, n_tstats))
    except IntegrityError:
        db.rollback()
        return IngestResult("skipped", espn_id)
    except Exception as exc:
        db.rollback()
        raise IngestError(espn_id, exc) from exc

    if res.status == "ingested":
        _persist_injuries(db, parser, summary, sport)
        if sport == "nba":
            from src.config.settings import settings
            from src.nba_analytics.espn_shots import persist_game_shots
            persist_game_shots(db, summary, settings, datetime.utcnow())
    return res
