"""Translate a fallback provider's ids to ESPN ids before a body leaves the gateway (ID-01, ID-03).

translate_ids works on a deep copy and returns (new_body, unmapped). Only ESPN ids come out:
a game, team or player with no decided or auto-matchable ESPN id is omitted and counted, never
given a made-up id. Scoreboard games are dropped from the list; a single-game body (summary,
plays, boxscore) whose game cannot be mapped raises UnmappedGame so the caller can treat it like
an exhausted chain. Boxscore player entries are dropped individually.

Matching always runs (WR-04 owner decision, 2026-12-09): decided link first, else the game
schedule matcher / exact player matcher. Link writes (link_record: auto links and quarantined
review rows) happen only when allow_writes is true; the caller owns the transaction. With
allow_writes false the matchers run read-only: an exact, unambiguous match is served with its
ESPN id and nothing is added to the session; misses are omitted, counted and kept in a 15-minute
negative cache. Locked links (confirmed/rejected) always win. This module never commits.
"""
from __future__ import annotations

import copy
import logging
from datetime import date, datetime
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.core.resilience import redact_secrets
from src.linking import service
from src.linking.cache import match_game_cached, match_player_cached
from src.linking.keys import DECIDED_STATUSES
from src.linking.matcher import _resolved_team_id_for
from src.linking.records import ProviderRecord
from src.models import Game, NflverseGame, ProviderIdLink
from src.providers import base

logger = logging.getLogger(__name__)


class UnmappedGame(Exception):
    """A single-game body whose game id has no ESPN mapping."""


def _decided_espn(db: Session, provider: str, sport: str, entity_type: str, key) -> Optional[str]:
    internal = db.execute(
        select(ProviderIdLink.internal_key).where(
            ProviderIdLink.provider == provider, ProviderIdLink.sport == sport,
            ProviderIdLink.entity_type == entity_type, ProviderIdLink.provider_key == str(key),
            ProviderIdLink.status.in_(DECIDED_STATUSES), ProviderIdLink.internal_key.is_not(None),
        )
    ).scalar_one_or_none()
    if internal and internal.startswith("espn:"):
        return internal.split(":", 1)[1]
    return None


def _has_locked_link(db: Session, provider: str, sport: str, entity_type: str, key) -> bool:
    """True when a human already decided this provider key (any status, e.g. rejected)."""
    return db.execute(
        select(ProviderIdLink.id).where(
            ProviderIdLink.provider == provider, ProviderIdLink.sport == sport,
            ProviderIdLink.entity_type == entity_type, ProviderIdLink.provider_key == str(key),
            ProviderIdLink.locked.is_(True),
        )
    ).first() is not None


def _team_id(db, provider, sport, team) -> Optional[str]:
    if not isinstance(team, dict) or team.get("id") is None:
        return None
    rec = ProviderRecord(provider, sport, "team", str(team["id"]))
    return _resolved_team_id_for(db, rec, team["id"])


def _auto_espn(result) -> Optional[str]:
    link = result.link
    if link.status in DECIDED_STATUSES and link.internal_key and link.internal_key.startswith("espn:"):
        return link.internal_key.split(":", 1)[1]
    return None


def _game_id(db, provider, sport, game: dict, body: dict, home_id, away_id,
             allow_writes: bool) -> Optional[str]:
    raw = game.get("id") if game.get("id") is not None else game.get("gameId")
    if raw is None:
        return None
    found = _decided_espn(db, provider, sport, "game", raw)
    if found is not None:
        return found
    if not allow_writes and _has_locked_link(db, provider, sport, "game", raw):
        # A reviewer decided this key (e.g. rejected it): never let a read-only match override it.
        # With writes on, link_record's locked path gives the same answer.
        return None
    home, away = game.get("homeTeam"), game.get("awayTeam")
    extra = {
        "season": game.get("season", body.get("season")),
        "season_type": game.get("season_type", game.get("seasonType", body.get("season_type", body.get("seasonType")))),
        "week": game.get("week", body.get("week")),
        "kickoff_utc": game.get("kickoff_utc", game.get("startTime")),
        "home_team_key": str(home["id"]) if isinstance(home, dict) and home.get("id") is not None else None,
        "away_team_key": str(away["id"]) if isinstance(away, dict) and away.get("id") is not None else None,
    }
    rec = ProviderRecord(provider, sport, "game", str(raw), extra=extra)
    if allow_writes:
        return _auto_espn(service.link_record(db, rec))
    # Read-only (WR-04): same matcher, nothing written; misses go to the negative cache.
    outcome = match_game_cached(db, rec)
    if outcome.kind != "auto" or not outcome.internal_key or not outcome.internal_key.startswith("espn:"):
        return None
    return outcome.internal_key.split(":", 1)[1]


def _set_possession(game: dict, team_map: dict) -> None:
    """Situation possession holds a team id: map it through the game's own teams, else null it."""
    for key in ("situation", "currentSituation"):
        sit = game.get(key)
        if not isinstance(sit, dict):
            continue
        for field in ("possession", "possessionTeam"):
            if sit.get(field) is not None:
                sit[field] = team_map.get(str(sit[field]))


def _set_game(db, provider, sport, game: dict, body: dict, allow_writes: bool,
              team_map: Optional[dict] = None) -> bool:
    """Rewrite game ids in place to ESPN ids. False when the game (or a team) cannot be mapped.

    Each side is checked on its own: a side carrying an id must map, or the game is dropped.
    team_map, when given, is filled with {provider team id: ESPN team id} for this game.
    """
    home, away = game.get("homeTeam"), game.get("awayTeam")
    has_home = isinstance(home, dict) and home.get("id") is not None
    has_away = isinstance(away, dict) and away.get("id") is not None
    home_id = _team_id(db, provider, sport, home) if has_home else None
    away_id = _team_id(db, provider, sport, away) if has_away else None
    if (has_home and home_id is None) or (has_away and away_id is None):
        return False
    espn = _game_id(db, provider, sport, game, body, home_id, away_id, allow_writes)
    if espn is None:
        return False
    teams: dict = {} if team_map is None else team_map
    if has_home:
        teams[str(home["id"])] = home_id
    if has_away:
        teams[str(away["id"])] = away_id
    for field in ("id", "gameId"):
        if field in game:
            game[field] = espn
    if has_home:
        home["id"] = home_id
    if has_away:
        away["id"] = away_id
    for side in (home, away):
        if isinstance(side, dict):
            _drop_logos(side)
    _set_possession(game, teams)
    return True


def _drop_logos(team: dict) -> None:
    """A provider logo URL can embed the provider's team id or UUID (and is another provider's
    image), so it never ships next to an ESPN team id. Shape is kept: keys stay, set to None.
    No ESPN logo is fetched or built here."""
    for field in ("logo", "logoDark", "logos"):
        if field in team:
            team[field] = None


def _game_row_teams(db, sport, espn_game_id) -> tuple[Optional[str], Optional[str]]:
    """(home, away) ESPN team ids of an already-mapped ESPN game: Game row first, then the
    nflverse schedule row (NFL), whose team codes are nflverse's own and resolve via its table."""
    if espn_game_id is None:
        return None, None
    g = db.execute(select(Game).where(Game.sport == sport, Game.espn_id == str(espn_game_id))).scalar_one_or_none()
    if g is not None and (g.home_team_id or g.away_team_id):
        return (str(g.home_team_id) if g.home_team_id else None,
                str(g.away_team_id) if g.away_team_id else None)
    if sport == "nfl":
        rows = db.execute(select(NflverseGame).where(NflverseGame.espn == str(espn_game_id))).scalars().all()
        if len(rows) == 1:
            from src.nflverse.teams import UnknownTeamCode, resolve_team
            try:
                return (resolve_team(rows[0].home_team, historical=True),
                        resolve_team(rows[0].away_team, historical=True))
            except UnknownTeamCode:
                return None, None
    return None, None


class _SideTeams:
    """ESPN team ids for the two sides of one mapped game, plus the provider's own side labels.

    A side label (box side `team`, leader `team`) is a display abbreviation, not an id. It is only
    compared with the same body's homeTeam/awayTeam labels (same provider), never looked up as a
    provider team key and never compared with another provider's abbreviation."""

    def __init__(self, db, sport, game: dict):
        home, away = game.get("homeTeam"), game.get("awayTeam")
        self.home = home if isinstance(home, dict) else None
        self.away = away if isinstance(away, dict) else None
        # After _set_game, a side id is already the ESPN team id.
        home_id = self.home.get("id") if self.home else None
        away_id = self.away.get("id") if self.away else None
        if home_id is None or away_id is None:
            espn_game = game.get("id") if game.get("id") is not None else game.get("gameId")
            row_home, row_away = _game_row_teams(db, sport, espn_game)
            home_id = home_id if home_id is not None else row_home
            away_id = away_id if away_id is not None else row_away
        self.home_id = str(home_id) if home_id is not None else None
        self.away_id = str(away_id) if away_id is not None else None

    @staticmethod
    def _labels(side: Optional[dict]) -> set:
        if not side:
            return set()
        return {str(v).strip().upper() for v in (side.get("abbreviation"), side.get("team"))
                if isinstance(v, str) and v.strip()}

    def for_label(self, label) -> Optional[str]:
        if not isinstance(label, str) or not label.strip():
            return None
        want = label.strip().upper()
        on_home, on_away = want in self._labels(self.home), want in self._labels(self.away)
        if on_home and not on_away:
            return self.home_id
        if on_away and not on_home:
            return self.away_id
        return None

    def for_side(self, side: dict) -> Optional[str]:
        if side is self.home:
            return self.home_id
        if side is self.away:
            return self.away_id
        return self.for_label(side.get("team"))


def _drop_headshot(entry: dict) -> None:
    """A provider headshot URL usually embeds the provider's player id (and is another provider's
    image), so it never ships next to an ESPN id. Shape is kept: the key stays, set to None."""
    if "headshot" in entry:
        entry["headshot"] = None


def _birth(value) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def _translate_players(db, provider, sport, body: dict, allow_writes: bool,
                       resolved: Optional[dict] = None,
                       side_teams: Optional[_SideTeams] = None) -> int:
    unmapped = 0
    seen: set[int] = set()
    sides = [body.get("homeTeam"), body.get("awayTeam")] + list(body.get("teams") or [])
    resolved = {} if resolved is None else resolved
    side_teams = _SideTeams(db, sport, body) if side_teams is None else side_teams
    for side in sides:
        if not isinstance(side, dict) or id(side) in seen:
            continue
        seen.add(id(side))
        team_key = side.get("team")
        espn_team = side_teams.for_side(side)
        for cat in side.get("categories") or []:
            if not isinstance(cat, dict):
                continue
            kept = []
            for ath in cat.get("athletes") or []:
                raw = ath.get("id") if isinstance(ath, dict) else None
                if raw is None:
                    if isinstance(ath, dict):
                        _drop_headshot(ath)
                    kept.append(ath)
                    continue
                raw = str(raw)
                if raw not in resolved:
                    resolved[raw] = _resolve_player(db, provider, sport, ath, team_key, espn_team,
                                                    allow_writes)
                espn = resolved[raw]
                if espn is None:
                    unmapped += 1
                    continue
                ath["id"] = espn
                _drop_headshot(ath)
                kept.append(ath)
            cat["athletes"] = kept
    return unmapped


def _translate_people(db, provider, sport, entries: list, id_field: str, name_field: str,
                      team_field: str, resolved: dict, allow_writes: bool,
                      team_for) -> tuple[list, int]:
    """Map a list of player-bearing dicts (leaders, top performers) to ESPN player ids.

    team_for maps the entry's team field to an ESPN team id (or None). Entries whose player
    cannot be mapped are dropped and counted, never shipped with the provider's id."""
    kept, unmapped = [], 0
    for entry in entries:
        if not isinstance(entry, dict) or entry.get(id_field) is None:
            if isinstance(entry, dict):
                _drop_headshot(entry)
            kept.append(entry)
            continue
        raw = str(entry[id_field])
        if raw not in resolved:
            ath = {"id": raw, "name": entry.get(name_field), "position": entry.get("position"),
                   "birth_date": entry.get("birth_date") or entry.get("birthDate"),
                   "espn": entry.get("espn")}
            resolved[raw] = _resolve_player(db, provider, sport, ath, entry.get(team_field),
                                            team_for(entry.get(team_field)), allow_writes)
        espn = resolved[raw]
        if espn is None:
            unmapped += 1
            continue
        entry[id_field] = espn
        _drop_headshot(entry)
        kept.append(entry)
    return kept, unmapped


def _translate_game_extras(db, provider, sport, game: dict, team_map: dict, resolved: dict,
                           allow_writes: bool, side_teams: Optional[_SideTeams] = None) -> int:
    """Id fields beyond the game and its two teams: summary leaders, scoreboard top performers
    (player id and teamId) and season-series event ids. Unmappable values are dropped.

    A leader's `team` is the provider's abbreviation: it resolves through the same body's
    homeTeam/awayTeam (side_teams). A top performer's `teamId` is a provider team id of this
    game: it resolves through team_map."""
    unmapped = 0
    side_teams = _SideTeams(db, sport, game) if side_teams is None else side_teams
    leaders = game.get("leaders")
    if isinstance(leaders, list):
        game["leaders"], n = _translate_people(db, provider, sport, leaders, "athlete_id", "player",
                                               "team", resolved, allow_writes, side_teams.for_label)
        unmapped += n
    top = game.get("topPerformers")
    if isinstance(top, dict) and isinstance(top.get("players"), list):
        top["players"], n = _translate_people(
            db, provider, sport, top["players"], "id", "name", "teamId", resolved, allow_writes,
            lambda tid: team_map.get(str(tid)) if tid is not None else None)
        unmapped += n
        for entry in top["players"]:
            if isinstance(entry, dict) and entry.get("teamId") is not None:
                entry["teamId"] = team_map.get(str(entry["teamId"]))
    series = game.get("seasonSeries")
    if isinstance(series, dict) and isinstance(series.get("events"), list):
        events = []
        for ev in series["events"]:
            if isinstance(ev, dict) and ev.get("id") is not None:
                espn = _decided_espn(db, provider, sport, "game", ev["id"])
                if espn is None:
                    continue
                ev["id"] = espn
            events.append(ev)
        series["events"] = events
    return unmapped


def _resolve_player(db, provider, sport, ath: dict, team_key, espn_team,
                    allow_writes: bool) -> Optional[str]:
    raw = str(ath["id"])
    found = _decided_espn(db, provider, sport, "player", raw)
    if found is not None:
        return found
    if not allow_writes and _has_locked_link(db, provider, sport, "player", raw):
        # A reviewer decided this key (e.g. rejected it); a decided ESPN id was returned above.
        # Never let a read-only matcher run override it. With writes on, link_record's locked
        # path gives the same answer and records any conflict.
        return None
    # The player's team is compared by ESPN team id only (espn_team, resolved by the caller from
    # the mapped game's own sides), never by the provider's abbreviation. An unresolved team
    # leaves the profile without a team, so the exact-profile rule cannot fire and the player
    # quarantines.
    espn_team = str(espn_team) if espn_team else None
    rec = ProviderRecord(provider, sport, "player", raw, name=ath.get("name"),
                         team_key=str(team_key) if espn_team and team_key else None, position=ath.get("position"),
                         birth_date=_birth(ath.get("birth_date") or ath.get("birthDate")),
                         crosswalk={"espn": str(ath["espn"])} if ath.get("espn") else {},
                         extra={"espn_team_id": espn_team} if espn_team else {})
    outcome = match_player_cached(db, rec)
    if allow_writes and (outcome.kind == "auto" or outcome.reason != "negative_cache"):
        # Write the decision: auto links, and quarantine rows so a miss reaches the review queue.
        # A negative-cache hit means this window's miss was already written, so it is skipped.
        # The stored decision wins: link_record re-runs the matcher and may quarantine
        # (e.g. internal_already_linked under a race), so never report the cached outcome.
        return _auto_espn(service.link_record(db, rec))
    if outcome.kind != "auto" or not outcome.internal_key or not outcome.internal_key.startswith("espn:"):
        return None
    return outcome.internal_key.split(":", 1)[1]


def translate_ids(db: Session, sport: str, provider: str, capability: str, body: Any,
                  allow_writes: bool = False,
                  requested_game_id: Optional[str] = None) -> tuple[Any, int]:
    if not isinstance(body, dict):
        return body, 0
    out = copy.deepcopy(body)
    unmapped = 0
    resolved: dict[str, Optional[str]] = {}
    if capability == base.LIVE_SCOREBOARD:
        kept = []
        for game in out.get("games") or []:
            team_map: dict = {}
            if isinstance(game, dict) and _set_game(db, provider, sport, game, out, allow_writes, team_map):
                unmapped += _translate_game_extras(db, provider, sport, game, team_map, resolved,
                                                   allow_writes)
                kept.append(game)
            else:
                unmapped += 1
        if "games" in out:
            out["games"] = kept
    else:
        team_map = {}
        if not _set_game(db, provider, sport, out, out, allow_writes, team_map):
            logger.info("id_map unmapped=%d provider=%s sport=%s capability=%s",
                        1, redact_secrets(str(provider)), sport, capability)
            raise UnmappedGame(f"{sport}/{capability}")
        got = out.get("id") if out.get("id") is not None else out.get("gameId")
        if requested_game_id is not None and str(got) != str(requested_game_id):
            logger.warning("id_map game mismatch provider=%s sport=%s capability=%s",
                           redact_secrets(str(provider)), sport, capability)
            raise UnmappedGame(f"{sport}/{capability}: body is not the requested game")
        side_teams = _SideTeams(db, sport, out)
        unmapped += _translate_game_extras(db, provider, sport, out, team_map, resolved, allow_writes,
                                           side_teams)
        if capability == base.LIVE_BOXSCORE:
            unmapped += _translate_players(db, provider, sport, out, allow_writes, resolved, side_teams)
    if unmapped:
        logger.info("id_map unmapped=%d provider=%s sport=%s capability=%s",
                    unmapped, redact_secrets(str(provider)), sport, capability)
    return out, unmapped
