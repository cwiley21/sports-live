"""NFL and NBA standings built from our own stored final scores (no network, no ESPN).

CONTEXT constraints (phase 30, SUB-03):
- Tiebreakers are not applied beyond the documented sort (win %, wins, then point
  differential for NFL or games behind for NBA, then abbreviation).
- Seeds, zones and clinch markers are unavailable (None); the database cannot know them.
- NBA data is only as fresh as the last stored final; ``updated_at`` carries that date so
  the UI can say so. NFL data refreshes daily, so ``updated_at`` is the build time.
- MLB has no results in our data and is rejected; it stays ESPN-only.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.data.standings import STANDINGS_RULES, _chip
from src.data.standings_conferences import (
    NBA_CONFERENCE_ORDER,
    NBA_DIVISION_ORDER,
    NBA_GROUPS,
    NFL_CONFERENCE_ORDER,
    NFL_DIVISION_ORDER,
    NFL_GROUPS,
)
from src.data.standings_models import (
    StandingsConference,
    StandingsDivision,
    StandingsResponse,
    StandingsTeam,
)
from src.models import Game, NflverseGame
from src.nba_analytics.teams import TEAM_INFO as NBA_TEAM_INFO
from src.nflverse.teams import NFL_TEAM_ESPN_ID, TEAM_INFO as NFL_TEAM_INFO, canonical_abbr

_SUPPORTED = ("nfl", "nba")


def _short_name(name: str) -> str:
    if name.endswith("Trail Blazers"):
        return "Trail Blazers"
    return name.split()[-1]


def _rec(w: int, l: int, t: int) -> str:
    return f"{w}-{l}-{t}" if t else f"{w}-{l}"


class _Acc:
    """Per-team accumulator over finals (date-ordered)."""

    def __init__(self) -> None:
        self.games: list[tuple[Any, int, int, bool]] = []  # (sortkey, pf, pa, is_home)

    def add(self, key: Any, pf: int, pa: int, home: bool) -> None:
        self.games.append((key, pf, pa, home))

    def build(self) -> dict[str, Any]:
        games = sorted(self.games, key=lambda g: g[0])
        w = l = t = 0
        hw = hl = ht = aw = al = at = 0
        pf = pa = 0
        results: list[str] = []
        for _, f, a, home in games:
            pf += f
            pa += a
            r = "W" if f > a else "L" if f < a else "T"
            results.append(r)
            if r == "W":
                w += 1
                hw, aw = (hw + 1, aw) if home else (hw, aw + 1)
            elif r == "L":
                l += 1
                hl, al = (hl + 1, al) if home else (hl, al + 1)
            else:
                t += 1
                ht, at = (ht + 1, at) if home else (ht, at + 1)
        n = w + l + t
        streak = None
        if results:
            last = results[-1]
            run = 0
            for r in reversed(results):
                if r != last:
                    break
                run += 1
            streak = f"{last}{run}"
        recent = results[-10:]
        return {
            "wins": w, "losses": l, "ties": t,
            "win_pct": (w + 0.5 * t) / n if n else 0.0,
            "home": _rec(hw, hl, ht) if games else "0-0",
            "away": _rec(aw, al, at) if games else "0-0",
            "diff": pf - pa,
            "streak": streak,
            "last_ten": _rec(recent.count("W"), recent.count("L"), recent.count("T")),
        }


def _gb(leader: dict[str, Any], row: dict[str, Any]) -> float:
    return float(((leader["wins"] - row["wins"]) + (row["losses"] - leader["losses"])) / 2)


def _nfl_key(r: dict[str, Any]):
    return (-r["win_pct"], -r["wins"], -r["diff"], r["abbreviation"])


def _nba_key(r: dict[str, Any]):
    return (-r["win_pct"], -r["wins"], r["games_behind"], r["abbreviation"])


def _team(r: dict[str, Any]) -> StandingsTeam:
    return StandingsTeam(
        team_id=r["team_id"], abbreviation=r["abbreviation"], name=r["name"],
        short_name=_short_name(r["name"]), logo=r["logo"], seed=None,
        wins=r["wins"], losses=r["losses"], ties=r["ties"], win_pct=r["win_pct"],
        games_behind=r["games_behind"], home=r["home"], away=r["away"], diff=r["diff"],
        streak=r["streak"], last_ten=r["last_ten"], clincher=None, zone=None,
    )


def _assemble(sport, rows, groups, conf_order, div_order, key, gb_scope) -> list[StandingsConference]:
    """Fill games_behind, sort, and group rows into conferences and divisions."""
    by_scope: dict[Any, list[dict]] = {}
    for r in rows:
        r["conf"], r["conf_abbr"], r["div"], r["div_abbr"] = groups[r["group_key"]]
        by_scope.setdefault(r["conf_abbr"] if gb_scope == "conf" else r["div"], []).append(r)
    for members in by_scope.values():
        leader = min(members, key=lambda m: (-m["win_pct"], -m["wins"], -m.get("diff", 0), m["abbreviation"]))
        for m in members:
            m["games_behind"] = _gb(leader, m)
    rules = STANDINGS_RULES[sport]
    out = []
    for conf_abbr in conf_order:
        conf_rows = sorted((r for r in rows if r["conf_abbr"] == conf_abbr), key=key)
        divisions = []
        for div_name in div_order:
            div_rows = [r for r in conf_rows if r["div"] == div_name]
            if div_rows:
                divisions.append(StandingsDivision(
                    name=div_rows[0]["div"], abbreviation=div_rows[0]["div_abbr"],
                    teams=[_team(r) for r in div_rows]))
        out.append(StandingsConference(
            name=conf_rows[0]["conf"], abbreviation=conf_abbr, divisions=divisions,
            seeded=[_team(r) for r in conf_rows],
            cut_line_after=rules["cut_line_after"], play_in=rules["play_in"]))
    return out


def _build_nfl(db: Session, season: Optional[int], now: datetime) -> Optional[StandingsResponse]:
    if season is None:
        season = db.execute(
            select(func.max(NflverseGame.season)).where(
                NflverseGame.season_type == "REG",
                NflverseGame.home_score.isnot(None), NflverseGame.away_score.isnot(None))
        ).scalar()
        if season is None:
            return None
    games = list(db.execute(select(NflverseGame).where(NflverseGame.season == season)).scalars())
    scored = [g for g in games if g.home_score is not None and g.away_score is not None]
    reg = [g for g in scored if g.season_type == "REG"]
    if not reg:
        return None
    accs: dict[str, _Acc] = {a: _Acc() for a in NFL_GROUPS}
    for g in reg:
        # canonical_abbr also maps relocated codes (SD, OAK) used by nflverse for 2016-2019.
        h, a = canonical_abbr(g.home_team), canonical_abbr(g.away_team)
        key = (g.gameday or datetime.min, g.week or 0, g.game_id)
        if h in accs:
            accs[h].add(key, g.home_score, g.away_score, True)
        if a in accs:
            accs[a].add(key, g.away_score, g.home_score, False)
    rows = []
    for abbr, acc in accs.items():
        info = NFL_TEAM_INFO[NFL_TEAM_ESPN_ID[abbr]]
        rows.append({**acc.build(), "group_key": abbr, "team_id": info["id"], "abbreviation": abbr,
                     "name": info["name"], "logo": info["logo"]})
    # division games-behind uses the division leader; sort needs diff, which exists already
    conferences = _assemble("nfl", rows, NFL_GROUPS, NFL_CONFERENCE_ORDER, NFL_DIVISION_ORDER, _nfl_key, "div")
    scheduled = [g for g in games if g.week is not None]
    if scheduled and all(g.home_score is not None and g.away_score is not None for g in scheduled):
        phase = "offseason"
    elif any(g.season_type == "POST" for g in scored):
        phase = "postseason"
    else:
        phase = "in_season"
    return StandingsResponse(
        sport="nfl", season=season, phase=phase, chip=_chip("nfl", season, phase),
        diff_label=STANDINGS_RULES["nfl"]["diff_label"], has_last_ten=True,
        conferences=conferences, updated_at=now.astimezone(timezone.utc).isoformat(),
        is_stale=False, regular_season_available=True)


def _build_nba(db: Session, season: Optional[int], now: datetime) -> Optional[StandingsResponse]:
    cur = set(NBA_GROUPS)
    base = (Game.sport == "nba", Game.home_score.isnot(None), Game.away_score.isnot(None),
            Game.completed.is_(True))
    if season is None:
        season = db.execute(select(func.max(Game.season)).where(*base, Game.season_type == 2)).scalar()
        if season is None:
            return None
    finals = [g for g in db.execute(select(Game).where(*base, Game.season == season)).scalars()
              if g.home_team_id in cur and g.away_team_id in cur]
    reg = [g for g in finals if g.season_type == 2]
    if not reg:
        return None
    accs: dict[str, _Acc] = {t: _Acc() for t in NBA_GROUPS}
    for g in reg:
        key = (g.game_date or datetime.min, g.id)
        accs[g.home_team_id].add(key, g.home_score, g.away_score, True)
        accs[g.away_team_id].add(key, g.away_score, g.home_score, False)
    rows = []
    for tid, acc in accs.items():
        info = NBA_TEAM_INFO[tid]
        rows.append({**acc.build(), "group_key": tid, "team_id": tid, "abbreviation": info.abbr,
                     "name": info.name, "logo": info.logo})
    conferences = _assemble("nba", rows, NBA_GROUPS, NBA_CONFERENCE_ORDER, NBA_DIVISION_ORDER, _nba_key, "conf")
    phase = "postseason" if any(g.season_type in (3, 5) for g in finals) else "in_season"
    newest = max(g.game_date for g in finals if g.game_date is not None)
    if newest.tzinfo is None:
        newest = newest.replace(tzinfo=timezone.utc)
    return StandingsResponse(
        sport="nba", season=season, phase=phase, chip=_chip("nba", season, phase),
        diff_label=STANDINGS_RULES["nba"]["diff_label"], has_last_ten=True,
        conferences=conferences, updated_at=newest.astimezone(timezone.utc).isoformat(),
        is_stale=False, regular_season_available=True)


def build_db_standings(db: Session, sport: str, season: Optional[int] = None,
                       now: Optional[datetime] = None) -> Optional[StandingsResponse]:
    """Standings for ``sport`` from stored finals, or None when the season has no regular-season final."""
    if sport not in _SUPPORTED:
        raise ValueError(f"database standings unsupported for sport {sport!r}")
    now = now or datetime.now(timezone.utc)
    return (_build_nfl if sport == "nfl" else _build_nba)(db, season, now)
