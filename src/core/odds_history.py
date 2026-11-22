"""Append-only odds history: record game-odds and player-prop snapshots the app already fetched.

Helpers only add rows to the caller's session and flush; the caller's commit persists them.
A failure here is logged and swallowed (inside a savepoint) so it never breaks an odds refresh.
"""

import hashlib
import logging
from datetime import datetime
from typing import Iterable, Optional

from sqlalchemy.orm import Session

from src.models import GameOddsHistory, PlayerPropHistory

logger = logging.getLogger(__name__)

_GAME_FIELDS = ("home_ml_odds", "away_ml_odds", "spread", "spread_odds", "spread_away_odds",
                "total", "over_odds", "under_odds", "source")
_PROP_FIELDS = ("player_name", "team", "line", "price", "source")


_FLOAT_FIELDS = frozenset({"spread", "total", "line"})


def _norm(field: str, value):
    """Hash what the column stores: -3 and -3.0 are one spread; -110.0 and -110 one price."""
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        return value
    if field in _FLOAT_FIELDS:
        return float(value)
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _digest(values: Iterable) -> str:
    return hashlib.sha1("|".join(repr(v) for v in values).encode("utf-8")).hexdigest()


def _field_digest(obj, fields: tuple) -> str:
    return _digest(_norm(f, getattr(obj, f, None)) for f in fields)


def _utcnow() -> datetime:
    return datetime.utcnow()


def _game_values(record) -> dict:
    return {f: getattr(record, f, None) for f in _GAME_FIELDS}


def _record_game(db: Session, record, now: datetime) -> bool:
    values = _game_values(record)
    digest = _field_digest(record, _GAME_FIELDS)
    last = (db.query(GameOddsHistory.content_hash)
            .filter(GameOddsHistory.game_id == record.game_id, GameOddsHistory.sport == record.sport)
            .order_by(GameOddsHistory.fetched_at.desc(), GameOddsHistory.id.desc()).first())
    if last is not None and last[0] == digest:
        return False
    db.add(GameOddsHistory(game_id=record.game_id, sport=record.sport, content_hash=digest,
                           fetched_at=now, **values))
    db.flush()
    return True


def record_game_odds_snapshot(db: Session, record) -> bool:
    """Add a history row for a GameOdds-like record unless it equals the latest snapshot."""
    try:
        with db.begin_nested():
            return _record_game(db, record, _utcnow())
    except Exception:
        logger.warning("odds history: game snapshot failed", exc_info=True)
        return False


def _record_props(db: Session, props: list, now: datetime) -> int:
    """One snapshot per (game, sport, player, stat) is the SET of its rows in this fetch.

    A fetch can carry several lines for one player and stat (alternate lines). The whole set is
    compared with the set stored at that key's most recent fetched_at; when it differs, every row
    of the set is written at `now`, so a key's latest fetched_at holds its full set as last seen.

    Only keys present in this fetch are visited: when a player/stat disappears from the board
    no withdrawal row is written, so the last snapshot of a withdrawn line stays its latest one.
    """
    groups: dict[tuple, list] = {}
    for p in props:
        groups.setdefault((p.game_id, p.sport, p.player_id, p.stat_type), []).append(p)
    written = 0
    for (game_id, sport, player_id, stat_type), rows in groups.items():
        key_filter = (PlayerPropHistory.game_id == game_id, PlayerPropHistory.sport == sport,
                      PlayerPropHistory.player_id == player_id,
                      PlayerPropHistory.stat_type == stat_type)
        last_at = (db.query(PlayerPropHistory.fetched_at).filter(*key_filter)
                   .order_by(PlayerPropHistory.fetched_at.desc()).first())
        previous = set()
        if last_at is not None:
            previous = {h for (h,) in db.query(PlayerPropHistory.content_hash)
                        .filter(*key_filter, PlayerPropHistory.fetched_at == last_at[0])}
        digests = {_field_digest(p, _PROP_FIELDS): p for p in rows}
        if set(digests) == previous:
            continue
        for digest, p in digests.items():
            db.add(PlayerPropHistory(
                game_id=game_id, sport=sport, player_id=player_id, player_name=p.player_name,
                team=p.team, stat_type=stat_type, line=p.line, price=p.price, source=p.source,
                content_hash=digest, fetched_at=now))
            written += 1
    db.flush()
    return written


def record_prop_snapshots(db: Session, props: Iterable, *, now: Optional[datetime] = None,
                          strict: bool = False) -> int:
    """Add history rows for PlayerProp-like objects whose values changed. Returns rows written.

    `now` (naive UTC) stamps the rows when given; omitted, the current time is used. A failure rolls back the
    savepoint; it is logged and swallowed (returns 0) unless `strict`, in which case it is re-raised so a caller
    that records something alongside the history (the Lab capture ledger) can roll that back too.
    """
    props = list(props)
    if not props:
        return 0
    try:
        with db.begin_nested():
            return _record_props(db, props, now if now is not None else _utcnow())
    except Exception:
        if strict:
            raise
        logger.warning("odds history: prop snapshots failed", exc_info=True)
        return 0
