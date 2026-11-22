"""NFL ESPN parser. Pure functions over saved/fetched ESPN JSON; no network."""
from __future__ import annotations

from datetime import date
from typing import Any, Optional

from src.ingest.parse_util import (
    map_roster_status, parse_birth_date, parse_clock_seconds, split_made_att, split_sacks, to_float, to_int,
)
from src.ingest.sports.base import (
    ParsedGame, ParsedPlayerLine, ParsedRosterEntry, ParsedTeamLine,
)
from src.ingest.sports.nba import NBAParser, _d, _l, _parse_dt

# category -> {label: (typed column, converter)} for plain (non-split) values
_INT, _FLT = to_int, to_float
_SIMPLE: dict[str, dict[str, tuple[str, Any]]] = {
    "passing": {"YDS": ("pass_yds", _INT), "TD": ("pass_td", _INT), "INT": ("pass_int", _INT),
                "RTG": ("pass_rating", _FLT)},
    "rushing": {"CAR": ("rush_att", _INT), "YDS": ("rush_yds", _INT), "TD": ("rush_td", _INT),
                "LONG": ("rush_long", _INT)},
    "receiving": {"REC": ("rec", _INT), "TGTS": ("rec_tgts", _INT), "YDS": ("rec_yds", _INT),
                  "TD": ("rec_td", _INT), "LONG": ("rec_long", _INT)},
    "defensive": {"TOT": ("def_tot", _INT), "SOLO": ("def_solo", _INT), "SACKS": ("def_sacks", _FLT),
                  "TFL": ("def_tfl", _FLT), "PD": ("def_pd", _INT), "QB HTS": ("def_qb_hits", _INT)},
    "interceptions": {"INT": ("def_int", _INT), "YDS": ("def_int_yds", _INT), "TD": ("def_int_td", _INT)},
    "fumbles": {"LOST": ("fum_lost", _INT)},  # fumble recoveries (REC) stay raw-only
    "kicking": {"PTS": ("kick_pts", _INT)},
}


class NFLParser:
    sport = "nfl"

    # ---- seasons -------------------------------------------------------
    def season_label(self, year: int) -> str:
        return str(year)

    def current_espn_year(self, today: Optional[date] = None) -> int:
        today = today or date.today()
        # NFL season N runs through Feb N+1.
        return today.year if today.month >= 3 else today.year - 1

    def season_range(self, n: int, current_year: int) -> list[int]:
        return [current_year - i for i in range(n)]

    def include_event(self, season_type: int, week: Optional[int]) -> bool:
        if season_type in (1, 2):
            return True
        if season_type == 3:
            return week != 4  # Pro Bowl
        return False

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
            week=to_int(header.get("week")),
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
            merged: dict[str, ParsedPlayerLine] = {}
            for cat in _l(tp.get("statistics")):
                cname = cat.get("name") or ""
                labels = _l(cat.get("labels"))
                for a in _l(cat.get("athletes")):
                    ath = _d(a.get("athlete"))
                    if not ath.get("id"):
                        continue
                    pid = str(ath["id"])
                    line = merged.get(pid)
                    if line is None:
                        line = ParsedPlayerLine(
                            espn_player_id=pid,
                            name=ath.get("displayName") or ath.get("fullName") or "",
                            first_name=ath.get("firstName"),
                            last_name=ath.get("lastName"),
                            jersey=ath.get("jersey"),
                            headshot_url=_d(ath.get("headshot")).get("href"),
                            position_abbr=None,  # position comes from roster
                            team_id=team_id,
                            team_abbr=team_abbr,
                            starter=None,
                            did_not_play=False,
                            typed={}, raw={},
                        )
                        merged[pid] = line
                    stats = dict(zip(labels, _l(a.get("stats"))))
                    line.raw[cname] = stats
                    self._apply(cname, stats, line.typed)
            out.extend(merged.values())
        return out

    @staticmethod
    def _apply(cname: str, s: dict, t: dict) -> None:
        for lab, (col, fn) in _SIMPLE.get(cname, {}).items():
            if lab in s:
                t[col] = fn(s[lab])
        if cname == "passing":
            p = split_made_att(s.get("C/ATT"))
            t["pass_cmp"], t["pass_att"] = p if p else (None, None)
            k = split_sacks(s.get("SACKS"))
            t["pass_sacks"], t["pass_sack_yds"] = k if k else (None, None)
        elif cname == "kicking":
            p = split_made_att(s.get("FG"))
            t["kick_fgm"], t["kick_fga"] = p if p else (None, None)
            p = split_made_att(s.get("XP"))
            t["kick_xpm"], t["kick_xpa"] = p if p else (None, None)

    # ---- teams ---------------------------------------------------------
    def parse_team_stats(self, summary: dict) -> list[ParsedTeamLine]:
        comp = _d((_l(_d(summary.get("header")).get("competitions")) or [{}])[0])
        comps = {str(_d(c.get("team")).get("id")): c for c in _l(comp.get("competitors"))}
        scores = {tid: to_int(c.get("score")) for tid, c in comps.items()}
        out: list[ParsedTeamLine] = []
        for t in _l(_d(summary.get("boxscore")).get("teams")):
            team = _d(t.get("team"))
            tid = str(team.get("id", ""))
            s: dict[str, Any] = {}
            for x in _l(t.get("statistics")):
                if isinstance(x, dict) and x.get("name") not in s:  # first wins (names can repeat)
                    s[x.get("name")] = x.get("displayValue")
            typed = {
                "total_yds": to_int(s.get("totalYards")),
                # NET passing yards (sacks subtracted); differs from sum of player gross YDS.
                "pass_yds": to_int(s.get("netPassingYards")),
                "rush_yds": to_int(s.get("rushingYards")),
                "turnovers": to_int(s.get("turnovers")),
                "top_seconds": parse_clock_seconds(s.get("possessionTime")),
            }
            opp = [v for k, v in scores.items() if k != tid]
            out.append(ParsedTeamLine(
                team_id=tid,
                team_abbr=team.get("abbreviation", ""),
                home_away=_d(comps.get(tid)).get("homeAway", ""),
                points_for=scores.get(tid),
                points_against=opp[0] if opp else None,
                typed=typed,
                raw=dict(s),
            ))
        return out

    # ---- roster / injuries --------------------------------------------
    def parse_roster(self, roster_json: dict, team_id: str, team_abbr: str) -> list[ParsedRosterEntry]:
        out: list[ParsedRosterEntry] = []
        for grp in _l(_d(roster_json).get("athletes")):
            grp = _d(grp)
            gname = grp.get("position") if isinstance(grp.get("position"), str) else None
            for a in _l(grp.get("items")):
                if not isinstance(a, dict) or not a.get("id"):
                    continue
                injuries = [i for i in _l(a.get("injuries")) if isinstance(i, dict)]
                inj_statuses = [i.get("status") for i in injuries if i.get("status")]
                st = _d(a.get("status"))
                pos = _d(a.get("position"))
                status = map_roster_status(st.get("type"), st.get("name"), inj_statuses, group=gname)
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
                    injury_status=None if status in ("ir", "suspended") else (inj_statuses[0] if inj_statuses else None),
                    team_id=str(team_id),
                    team_abbr=team_abbr,
                    on_practice_squad=(gname == "practiceSquad"),
                    birth_date=parse_birth_date(a.get("dateOfBirth")),
                ))
        return out

    def parse_summary_injuries(self, summary: dict) -> list[dict]:
        # Same nested per-team shape as NBA; reuse rather than duplicate.
        return NBAParser().parse_summary_injuries(summary)


PARSER = NFLParser()
