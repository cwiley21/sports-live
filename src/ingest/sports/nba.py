"""NBA ESPN parser. Pure functions over saved/fetched ESPN JSON; no network."""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Optional

from src.ingest.parse_util import (
    map_roster_status, parse_birth_date, parse_minutes, parse_signed_int, split_made_att, to_int,
)
from src.ingest.sports.base import (
    ParsedGame, ParsedPlayerLine, ParsedRosterEntry, ParsedTeamLine,
)


def _d(v: Any) -> dict:
    return v if isinstance(v, dict) else {}


def _l(v: Any) -> list:
    return v if isinstance(v, list) else []


def _parse_dt(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _pair(stats: dict, key: str, a: str, b: str, out: dict) -> None:
    p = split_made_att(stats.get(key))
    out[a], out[b] = (p if p else (None, None))


class NBAParser:
    sport = "nba"

    # ---- seasons -------------------------------------------------------
    def season_label(self, year: int) -> str:
        return f"{year - 1}-{str(year)[-2:]}"

    def current_espn_year(self, today: Optional[date] = None) -> int:
        today = today or date.today()
        return today.year + 1 if today.month >= 9 else today.year

    def season_range(self, n: int, current_year: int) -> list[int]:
        return [current_year - i for i in range(n)]

    def include_event(self, season_type: int, week: Optional[int]) -> bool:
        return season_type in (1, 2, 3)

    # ---- game ----------------------------------------------------------
    def parse_game(self, summary: dict) -> ParsedGame:
        header = _d(summary.get("header"))
        comp = _d((_l(header.get("competitions")) or [{}])[0])
        season = _d(header.get("season"))
        stype = _d(comp.get("status")).get("type") or {}
        home = away = {}
        for c in _l(comp.get("competitors")):
            if c.get("homeAway") == "home":
                home = c
            elif c.get("homeAway") == "away":
                away = c
        venue = _d(_d(summary.get("gameInfo")).get("venue")).get("fullName")
        return ParsedGame(
            espn_id=str(header.get("id") or comp.get("id") or ""),
            sport=self.sport,
            season=to_int(season.get("year")) or 0,
            season_type=to_int(season.get("type")) or 0,
            week=None,
            game_date=_parse_dt(comp.get("date")),
            home_team_id=str(_d(home.get("team")).get("id", home.get("id", ""))),
            home_abbr=_d(home.get("team")).get("abbreviation", ""),
            away_team_id=str(_d(away.get("team")).get("id", away.get("id", ""))),
            away_abbr=_d(away.get("team")).get("abbreviation", ""),
            home_score=to_int(home.get("score")),
            away_score=to_int(away.get("score")),
            state=stype.get("state", ""),
            status_name=stype.get("name", ""),
            completed=bool(stype.get("completed")),
            venue=venue,
        )

    # ---- players -------------------------------------------------------
    def parse_boxscore_players(self, summary: dict) -> list[ParsedPlayerLine]:
        out: list[ParsedPlayerLine] = []
        for tp in _l(_d(summary.get("boxscore")).get("players")):
            team = _d(tp.get("team"))
            team_id, team_abbr = str(team.get("id", "")), team.get("abbreviation", "")
            for grp in _l(tp.get("statistics"))[:1]:
                labels = _l(grp.get("labels"))
                for a in _l(grp.get("athletes")):
                    ath = _d(a.get("athlete"))
                    if not ath.get("id"):
                        continue
                    vals = _l(a.get("stats"))
                    stats = dict(zip(labels, vals)) if vals else {}
                    typed: dict[str, Any] = {}
                    dnp = bool(a.get("didNotPlay")) or not stats
                    if not dnp:
                        typed["min"] = parse_minutes(stats.get("MIN"))
                        # "Played" = stats nonempty and min > 0 (ESPN `active` is unreliable).
                        if not typed["min"]:
                            dnp = True
                    if dnp:
                        typed = {}
                    else:
                        for lab, col in (("PTS", "pts"), ("REB", "reb"), ("AST", "ast"), ("TO", "tov"),
                                         ("STL", "stl"), ("BLK", "blk"), ("OREB", "oreb"),
                                         ("DREB", "dreb"), ("PF", "pf")):
                            typed[col] = to_int(stats.get(lab))
                        _pair(stats, "FG", "fgm", "fga", typed)
                        _pair(stats, "3PT", "fg3m", "fg3a", typed)
                        _pair(stats, "FT", "ftm", "fta", typed)
                        typed["plus_minus"] = parse_signed_int(stats.get("+/-"))
                    out.append(ParsedPlayerLine(
                        espn_player_id=str(ath["id"]),
                        name=ath.get("displayName") or ath.get("fullName") or "",
                        first_name=ath.get("firstName"),
                        last_name=ath.get("lastName"),
                        jersey=ath.get("jersey"),
                        headshot_url=_d(ath.get("headshot")).get("href"),
                        position_abbr=_d(ath.get("position")).get("abbreviation"),
                        team_id=team_id,
                        team_abbr=team_abbr,
                        starter=a.get("starter") if isinstance(a.get("starter"), bool) else None,
                        did_not_play=dnp,
                        typed=typed,
                        raw={"stats": stats},
                    ))
        return out

    # ---- teams ---------------------------------------------------------
    def parse_team_stats(self, summary: dict) -> list[ParsedTeamLine]:
        comp = _d((_l(_d(summary.get("header")).get("competitions")) or [{}])[0])
        comps = {str(_d(c.get("team")).get("id")): c for c in _l(comp.get("competitors"))}
        scores = {tid: to_int(c.get("score")) for tid, c in comps.items()}
        out: list[ParsedTeamLine] = []
        for t in _l(_d(summary.get("boxscore")).get("teams")):
            team = _d(t.get("team"))
            tid = str(team.get("id", ""))
            s = {x.get("name"): x.get("displayValue") for x in _l(t.get("statistics")) if isinstance(x, dict)}
            typed: dict[str, Any] = {}
            _pair(s, "fieldGoalsMade-fieldGoalsAttempted", "fgm", "fga", typed)
            _pair(s, "threePointFieldGoalsMade-threePointFieldGoalsAttempted", "fg3m", "fg3a", typed)
            _pair(s, "freeThrowsMade-freeThrowsAttempted", "ftm", "fta", typed)
            typed["reb"] = to_int(s.get("totalRebounds"))
            typed["ast"] = to_int(s.get("assists"))
            typed["tov"] = to_int(s.get("turnovers"))  # NOT totalTurnovers (kept in raw)
            opp_scores = [v for k, v in scores.items() if k != tid]
            out.append(ParsedTeamLine(
                team_id=tid,
                team_abbr=team.get("abbreviation", ""),
                home_away=_d(comps.get(tid)).get("homeAway", ""),
                points_for=scores.get(tid),
                points_against=opp_scores[0] if opp_scores else None,
                typed=typed,
                raw={"stats": s},
            ))
        return out

    # ---- roster / injuries --------------------------------------------
    def parse_roster(self, roster_json: dict, team_id: str, team_abbr: str) -> list[ParsedRosterEntry]:
        out: list[ParsedRosterEntry] = []
        for a in _l(_d(roster_json).get("athletes")):
            if not isinstance(a, dict) or not a.get("id"):
                continue
            injuries = [i for i in _l(a.get("injuries")) if isinstance(i, dict)]
            inj_statuses = [i.get("status") for i in injuries if i.get("status")]
            st = _d(a.get("status"))
            pos = _d(a.get("position"))
            out.append(ParsedRosterEntry(
                espn_player_id=str(a["id"]),
                name=a.get("displayName") or a.get("fullName") or "",
                first_name=a.get("firstName"),
                last_name=a.get("lastName"),
                jersey=a.get("jersey"),
                position_abbr=pos.get("abbreviation"),
                position_name=pos.get("name"),
                headshot_url=_d(a.get("headshot")).get("href"),
                experience_years=to_int(_d(a.get("experience")).get("years")),
                roster_status=map_roster_status(st.get("type"), st.get("name"), inj_statuses),
                injury_status=inj_statuses[0] if inj_statuses else None,
                team_id=str(team_id),
                team_abbr=team_abbr,
                birth_date=parse_birth_date(a.get("dateOfBirth")),
            ))
        return out

    def parse_summary_injuries(self, summary: dict) -> list[dict]:
        out: list[dict] = []
        for entry in _l(_d(summary).get("injuries")):
            entry = _d(entry)
            tid = _d(entry.get("team")).get("id")
            for inj in _l(entry.get("injuries")):
                inj = _d(inj)
                aid = _d(inj.get("athlete")).get("id")
                if aid is None:
                    continue
                det = _d(inj.get("details"))
                out.append({
                    "team_id": str(tid) if tid is not None else None,
                    "athlete_id": str(aid),
                    "status": inj.get("status"),
                    "detail": det.get("detail") or None,
                    "return_date": det.get("returnDate") or None,
                })
        return out


PARSER = NBAParser()
