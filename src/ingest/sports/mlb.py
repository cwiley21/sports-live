"""MLB ESPN parser. Pure functions over saved/fetched ESPN JSON; no network."""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Optional

from src.ingest.parse_util import map_roster_status, parse_birth_date, outs_from_ip, split_made_att, to_int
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


# ESPN group key -> PlayerGameStat column. Only keys ESPN provides per athlete are mapped;
# bat_2b/bat_3b/bat_sb/bat_hbp and pit_bf are team-only in the boxscore and stay NULL.
_BAT_KEYS = (("atBats", "bat_ab"), ("runs", "bat_r"), ("hits", "bat_h"), ("RBIs", "bat_rbi"),
             ("homeRuns", "bat_hr"), ("walks", "bat_bb"), ("strikeouts", "bat_so"),
             ("pitches", "bat_pitches"))
_PIT_KEYS = (("hits", "pit_h"), ("runs", "pit_r"), ("earnedRuns", "pit_er"), ("walks", "pit_bb"),
             ("strikeouts", "pit_k"), ("homeRuns", "pit_hr"), ("pitches", "pit_pitches"))
# Substrings of roster status/injury text meaning the player is on an injured list.
_IL_MARKERS = ("injured", " il", "-il", "60-day", "15-day", "10-day", "7-day")


class MLBParser:
    sport = "mlb"

    # ---- seasons -------------------------------------------------------
    def season_label(self, year: int) -> str:
        return str(year)

    def current_espn_year(self, today: Optional[date] = None) -> int:
        # KNOWN LIMITATION: Jan-Feb maps to the prior year, so late-February spring
        # training games are not discovered live (backfill still covers them).
        today = today or date.today()
        return today.year if today.month >= 3 else today.year - 1

    def season_range(self, n: int, current_year: int) -> list[int]:
        return [current_year - i for i in range(n)]

    def include_event(self, season_type: int, week: Optional[int]) -> bool:
        return season_type in (1, 2, 3)

    # ---- game ----------------------------------------------------------
    def parse_game(self, summary: dict) -> ParsedGame:
        header = _d(summary.get("header"))
        comp = _d((_l(header.get("competitions")) or [{}])[0])
        season = _d(header.get("season"))
        stype = _d(_d(comp.get("status")).get("type"))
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
            lines: dict[str, ParsedPlayerLine] = {}
            for grp in _l(tp.get("statistics")):
                grp = _d(grp)
                gtype = str(grp.get("type") or grp.get("name") or "").lower()
                if gtype not in ("batting", "pitching"):
                    continue
                keys = _l(grp.get("keys")) or _l(grp.get("labels"))
                labels = _l(grp.get("labels"))
                for a in _l(grp.get("athletes")):
                    a = _d(a)
                    ath = _d(a.get("athlete"))
                    stats = _l(a.get("stats"))
                    if not ath.get("id") or not any(str(v).strip() for v in stats):
                        continue
                    vals = dict(zip(keys, stats))
                    pid = str(ath["id"])
                    line = lines.get(pid)
                    if line is None:
                        line = ParsedPlayerLine(
                            espn_player_id=pid,
                            name=ath.get("displayName") or ath.get("fullName") or "",
                            first_name=ath.get("firstName"),
                            last_name=ath.get("lastName"),
                            jersey=ath.get("jersey"),
                            headshot_url=_d(ath.get("headshot")).get("href"),
                            position_abbr=_d(a.get("position") or ath.get("position")).get("abbreviation"),
                            team_id=team_id,
                            team_abbr=team_abbr,
                            starter=None,
                            did_not_play=False,
                            typed={},
                            raw={},
                        )
                        lines[pid] = line
                        out.append(line)
                    if isinstance(a.get("starter"), bool):
                        line.starter = bool(line.starter) or a["starter"]
                    typed = line.typed
                    line.raw[gtype] = dict(zip(labels, stats)) if labels else vals
                    if gtype == "batting":
                        for k, col in _BAT_KEYS:
                            if k in vals:
                                typed[col] = to_int(vals[k])
                    else:
                        for k, col in _PIT_KEYS:
                            if k in vals:
                                typed[col] = to_int(vals[k])
                        if "fullInnings.partInnings" in vals:
                            typed["pit_outs"] = outs_from_ip(vals["fullInnings.partInnings"])
                        pair = split_made_att(vals.get("pitches-strikes"))
                        if pair:
                            typed["pit_pitches"], typed["pit_strikes"] = pair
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
            groups: dict[str, dict] = {}
            for g in _l(t.get("statistics")):
                g = _d(g)
                groups[str(g.get("name") or "")] = {
                    s.get("name"): s.get("displayValue")
                    for s in _l(g.get("stats")) if isinstance(s, dict)
                }
            bat, fld = groups.get("batting", {}), groups.get("fielding", {})
            c = _d(comps.get(tid))
            typed: dict[str, Any] = {}
            for col, val in (
                ("hits", bat.get("hits", c.get("hits"))),
                ("home_runs", bat.get("homeRuns")),
                ("walks", bat.get("walks")),
                ("strikeouts", bat.get("strikeouts")),
                ("errors", fld.get("errors", c.get("errors"))),
                ("lob", bat.get("runnersLeftOnBase")),
            ):
                v = to_int(val)
                if v is not None:
                    typed[col] = v
            opp_scores = [v for k, v in scores.items() if k != tid]
            out.append(ParsedTeamLine(
                team_id=tid,
                team_abbr=team.get("abbreviation", ""),
                home_away=c.get("homeAway", "") or t.get("homeAway", ""),
                points_for=scores.get(tid),
                points_against=opp_scores[0] if opp_scores else None,
                typed=typed,
                raw={"stats": groups,
                     "linescores": [x.get("displayValue") for x in _l(c.get("linescores"))
                                    if isinstance(x, dict)]},
            ))
        return out

    # ---- roster / injuries --------------------------------------------
    @staticmethod
    def _roster_athletes(roster_json: dict) -> list[dict]:
        flat: list[dict] = []
        for item in _l(_d(roster_json).get("athletes")):
            if not isinstance(item, dict):
                continue
            if isinstance(item.get("items"), list):
                flat.extend(x for x in item["items"] if isinstance(x, dict))
            else:
                flat.append(item)
        return flat

    def parse_roster(self, roster_json: dict, team_id: str, team_abbr: str) -> list[ParsedRosterEntry]:
        out: list[ParsedRosterEntry] = []
        for a in self._roster_athletes(roster_json):
            if not a.get("id"):
                continue
            injuries = [i for i in _l(a.get("injuries")) if isinstance(i, dict)]
            inj_statuses = [i.get("status") for i in injuries if i.get("status")]
            st = _d(a.get("status"))
            pos = _d(a.get("position"))
            status = map_roster_status(st.get("type"), st.get("name"), inj_statuses)
            if status == "active":
                blob = " " + " | ".join(
                    str(x).lower() for x in (st.get("type"), st.get("name"), *inj_statuses) if x)
                if any(m in blob for m in _IL_MARKERS):
                    status = "ir"
                elif "minor" in blob or "optioned" in blob:
                    status = "inactive"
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
                roster_status=status,
                injury_status=inj_statuses[0] if inj_statuses else None,
                team_id=str(team_id),
                team_abbr=team_abbr,
                birth_date=parse_birth_date(a.get("dateOfBirth")),
            ))
        return out

    def parse_summary_injuries(self, summary: dict) -> list[dict]:
        from src.ingest.sports.nba import NBAParser
        return NBAParser().parse_summary_injuries(summary)


PARSER = MLBParser()
