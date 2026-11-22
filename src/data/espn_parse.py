"""Pure, defensive ESPN payload parsers shared by nfl.py / nba.py (and Phase 6 MLB).

No I/O. Every helper tolerates missing/odd fields and returns None / [] / {} instead of raising.
"""
from __future__ import annotations

from typing import Any, Optional

_INJURY_ORDER = {"O": 0, "D": 1, "Q": 2}


def _d(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _l(value: Any) -> list:
    return value if isinstance(value, list) else []


def _to_int_or_none(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def parse_logo(team: Any, dark: bool = False) -> Optional[str]:
    """Scoreboard teams carry `logo`/`logoDark`; summary teams carry `logos[]` with `rel` tags."""
    team = _d(team)
    direct = team.get("logoDark") if dark else team.get("logo")
    if direct:
        return direct
    logos = [x for x in _l(team.get("logos")) if isinstance(x, dict) and x.get("href")]
    if dark:
        for lg in logos:
            rel = lg.get("rel") or []
            if "dark" in rel and "scoreboard" not in rel:
                return lg["href"]
        for lg in logos:
            if "dark" in (lg.get("rel") or []):
                return lg["href"]
        return None
    for lg in logos:
        if "dark" not in (lg.get("rel") or []):
            return lg["href"]
    return logos[0]["href"] if logos else None


def parse_record(comp: Any) -> Optional[str]:
    comp = _d(comp)
    for key in ("records", "record"):
        entries = [r for r in _l(comp.get(key)) if isinstance(r, dict)]
        for r in entries:
            if r.get("type") == "total" or r.get("name") == "overall":
                return r.get("displayValue") or r.get("summary")
        if entries and key == "record":
            return entries[0].get("displayValue") or entries[0].get("summary")
    return None


def parse_linescores(comp: Any) -> Optional[list[int]]:
    out = []
    for ls in _l(_d(comp).get("linescores")):
        ls = _d(ls)
        val = _to_int_or_none(ls.get("value"))
        if val is None:
            val = _to_int_or_none(ls.get("displayValue"))
        out.append(val if val is not None else 0)
    return out or None


def parse_team(comp: Any, team: Any = None) -> dict:
    comp = _d(comp)
    team = _d(team) if team is not None else _d(comp.get("team"))
    return {
        "id": team.get("id"),
        "abbreviation": team.get("abbreviation"),
        "name": team.get("displayName"),
        "displayName": team.get("displayName"),
        "logo": parse_logo(team),
        "logoDark": parse_logo(team, dark=True),
        "color": team.get("color"),
        "alternateColor": team.get("alternateColor"),
        "record": parse_record(comp),
        "score": _to_int_or_none(comp.get("score")) or 0,
        "linescores": parse_linescores(comp),
        "homeAway": comp.get("homeAway"),
    }


def parse_odds(source: Any) -> Optional[dict]:
    src = _d(source)
    if not src:
        return None
    provider = _d(src.get("provider")).get("name") or _d(src.get("provider")).get("displayName")
    out = {
        "details": src.get("details"),
        "overUnder": src.get("overUnder"),
        "spread": src.get("spread"),
        "provider": provider,
    }
    if all(v is None for v in out.values()):
        return None
    return out


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def parse_situation(source: Any) -> Optional[dict]:
    """Accepts a scoreboard competition or a summary root (both carry `situation`).

    Live key names are unverified; never raises, returns None when nothing usable is present.
    """
    sit = _d(_d(source).get("situation"))
    if not sit:
        return None
    down = _to_int_or_none(sit.get("down"))
    distance = _to_int_or_none(sit.get("distance"))
    text = sit.get("shortDownDistanceText") or sit.get("downDistanceText")
    if not text and down and down > 0 and distance is not None:
        text = f"{_ordinal(down)} & {distance}"
    possession = sit.get("possession")
    if isinstance(possession, dict):
        possession = possession.get("id")
    if possession is None:
        possession = _d(sit.get("possessionTeam")).get("id") or sit.get("possessionText")
    result = {
        "down": down,
        "distance": distance,
        "yardLine": sit.get("yardLine"),
        "downDistanceText": text,
        "possession": str(possession) if possession is not None else None,
        "isRedZone": bool(sit.get("isRedZone", False)),
        "lastPlay": _d(sit.get("lastPlay")).get("text"),
    }
    if all(v in (None, False) for v in result.values()):
        return None
    return result


def _header_comp(summary: dict) -> dict:
    comps = _l(_d(summary.get("header")).get("competitions"))
    return _d(comps[0]) if comps else {}


def _header_sides(summary: dict) -> dict[str, str]:
    """Map team id -> 'home'/'away' from the summary header."""
    return {
        str(_d(_d(c).get("team")).get("id")): _d(c).get("homeAway")
        for c in _l(_header_comp(summary).get("competitors"))
    }


def parse_injuries(summary: Any) -> dict:
    summary = _d(summary)
    sides = _header_sides(summary)
    out: dict[str, list] = {"home": [], "away": []}
    for group in _l(summary.get("injuries")):
        group = _d(group)
        side = sides.get(str(_d(group.get("team")).get("id")))
        if side not in out:
            continue
        rows = []
        for inj in _l(group.get("injuries")):
            inj = _d(inj)
            ath = _d(inj.get("athlete"))
            typ = _d(inj.get("type")).get("abbreviation")
            if not typ and inj.get("status"):
                typ = str(inj["status"])[:1].upper()
            rows.append({
                "name": ath.get("displayName") or ath.get("fullName"),
                "position": _d(ath.get("position")).get("abbreviation"),
                "status": inj.get("status"),
                "type": typ,
            })
        rows.sort(key=lambda r: _INJURY_ORDER.get(r["type"], 3))
        out[side] = rows[:6]
    return out


def parse_last_five(summary: Any) -> dict:
    summary = _d(summary)
    sides = _header_sides(summary)
    out: dict[str, list] = {"home": [], "away": []}
    for group in _l(summary.get("lastFiveGames")):
        group = _d(group)
        side = sides.get(str(_d(group.get("team")).get("id")))
        if side not in out:
            continue
        out[side] = [
            {
                "result": _d(e).get("gameResult"),
                "score": _d(e).get("score"),
                "atVs": _d(e).get("atVs"),
                "opponent": _d(_d(e).get("opponent")).get("abbreviation"),
            }
            for e in _l(group.get("events"))[:5]
        ]
    return out


def parse_season_series(summary: Any) -> Optional[dict]:
    series = [s for s in _l(_d(summary).get("seasonseries")) if isinstance(s, dict)]
    if not series:
        return None
    s = series[0]
    events = []
    for e in _l(s.get("events")):
        e = _d(e)
        sides = {}
        for c in _l(e.get("competitors")):
            c = _d(c)
            sides[c.get("homeAway")] = {
                "abbreviation": _d(c.get("team")).get("abbreviation"),
                "score": _to_int_or_none(c.get("score")),
                "winner": bool(c.get("winner")),
            }
        events.append({
            "id": e.get("id"),
            "date": e.get("date"),
            "status": _d(e.get("statusType")).get("shortDetail") or e.get("status"),
            "home": sides.get("home"),
            "away": sides.get("away"),
        })
    return {"summary": s.get("summary") or s.get("shortSummary"), "events": events}


def _team_stat_rows(team_entry: dict) -> list[dict]:
    rows = []
    for st in _l(team_entry.get("statistics")):
        st = _d(st)
        label = st.get("label") or st.get("abbreviation") or st.get("name")
        if label is None:
            continue
        rows.append({"label": label, "value": st.get("displayValue", st.get("value"))})
    return rows


def parse_team_stats(summary: Any) -> dict:
    summary = _d(summary)
    out: dict[str, list] = {"home": [], "away": []}
    sides = _header_sides(summary)
    for t in _l(_d(summary.get("boxscore")).get("teams")):
        t = _d(t)
        side = t.get("homeAway") or sides.get(str(_d(t.get("team")).get("id")))
        if side in out:
            out[side] = _team_stat_rows(t)
    return out


def _strip_team_prefix(text: Any, team: dict) -> Optional[str]:
    if not text:
        return None
    text = str(text)
    for prefix in (team.get("displayName"), team.get("location"), team.get("name"), team.get("shortDisplayName")):
        if prefix and text.startswith(prefix):
            return text[len(prefix):].strip() or text
    return text


def parse_boxscore_categories(summary: Any) -> list[dict]:
    """Per team: categories kept separate (flat-merging collides, e.g. passing YDS vs punting AVG)."""
    summary = _d(summary)
    box = _d(summary.get("boxscore"))
    stat_rows = {str(_d(_d(t).get("team")).get("id")): _team_stat_rows(_d(t)) for t in _l(box.get("teams"))}
    teams = []
    for team_data in _l(box.get("players")):
        team_data = _d(team_data)
        info = _d(team_data.get("team"))
        categories = []
        for cat in _l(team_data.get("statistics")):
            cat = _d(cat)
            labels = _l(cat.get("labels")) or _l(cat.get("names")) or _l(cat.get("keys"))
            athletes = []
            for a in _l(cat.get("athletes")):
                a = _d(a)
                ath = _d(a.get("athlete"))
                row = {
                    "id": str(ath["id"]) if ath.get("id") is not None else None,
                    "name": ath.get("displayName"),
                    "position": _d(ath.get("position")).get("abbreviation"),
                    "jersey": ath.get("jersey"),
                    "headshot": _d(ath.get("headshot")).get("href"),
                    "stats": dict(zip(labels, _l(a.get("stats")))),
                }
                if a.get("batOrder") is not None:  # MLB batting order (0 for pitchers); absent for NFL/NBA
                    row["batOrder"] = a["batOrder"]
                athletes.append(row)
            if athletes and all("batOrder" in r for r in athletes) and cat.get("type") == "batting":
                athletes.sort(key=lambda r: r["batOrder"])  # stable: subs keep their relative order
            name = cat.get("name")
            title = _strip_team_prefix(cat.get("text"), info)
            if not name and cat.get("type"):  # MLB groups: {type: batting|pitching}, no name/text
                name = str(cat["type"])
                title = name.title()
            if not name:
                name, title = "players", "Players"
            categories.append({
                "name": name,
                "title": title or str(name).title(),
                "labels": labels,
                "totals": dict(zip(labels, _l(cat.get("totals")))),
                "athletes": athletes,
            })
        teams.append({
            "team": info.get("abbreviation"),
            "categories": categories,
            "teamStats": stat_rows.get(str(info.get("id")), []),
        })
    return teams


def parse_venue(summary: Any) -> Optional[str]:
    return _d(_d(_d(summary).get("gameInfo")).get("venue")).get("fullName")


# Per-team "best overall line" leaders (NBA `rating`, MLB `MLBRating`), then single-stat fallbacks.
_TEAM_RATING_LEADERS = ("rating", "MLBRating", "points")


def _performer(entry: dict, category: Any, team_abbr: Optional[str]) -> Optional[dict]:
    athlete = _d(entry.get("athlete"))
    name = athlete.get("displayName") or athlete.get("fullName")
    if not name:
        return None
    team_id = _d(entry.get("team")).get("id") or _d(athlete.get("team")).get("id")
    return {
        "id": str(athlete["id"]) if athlete.get("id") is not None else None,
        "name": name,
        "shortName": athlete.get("shortName") or name,
        "teamId": str(team_id) if team_id is not None else None,
        "teamAbbr": team_abbr,
        "position": _d(athlete.get("position")).get("abbreviation"),
        "headshot": athlete.get("headshot") if isinstance(athlete.get("headshot"), str)
        else _d(athlete.get("headshot")).get("href"),
        "category": category,
        "line": entry.get("displayValue"),
    }


def parse_top_performers(competition: Any) -> Optional[dict]:
    """Scoreboard top performers for a game card.

    NBA/MLB: one best-line leader per team (away first) once the game has started.
    NFL: the competition-level passing/rushing/receiving leaders (season stats before kickoff).
    Returns {"scope": "game"|"season", "players": [...]} or None.
    """
    comp = _d(competition)
    state = _d(_d(comp.get("status")).get("type")).get("state")
    competitors = sorted(_l(comp.get("competitors")), key=lambda c: _d(c).get("homeAway") != "away")
    abbr_by_id = {
        str(_d(_d(c).get("team")).get("id")): _d(_d(c).get("team")).get("abbreviation") for c in competitors
    }

    if state in ("in", "post"):
        players = []
        for c in competitors:
            leaders = {(_d(g).get("name")): _l(_d(g).get("leaders")) for g in _l(_d(c).get("leaders"))}
            for key in _TEAM_RATING_LEADERS:
                if leaders.get(key):
                    p = _performer(_d(leaders[key][0]), None, _d(_d(c).get("team")).get("abbreviation"))
                    if p:
                        players.append(p)
                    break
        if players:
            return {"scope": "game", "players": players}

    players = []
    for group in _l(comp.get("leaders")):
        group = _d(group)
        if group.get("name") == "MLBRating":
            continue  # already covered per team above; pregame it is empty
        entries = _l(group.get("leaders"))
        if not entries:
            continue
        entry = _d(entries[0])
        team_id = _d(entry.get("team")).get("id") or _d(_d(entry.get("athlete")).get("team")).get("id")
        p = _performer(entry, group.get("shortDisplayName") or group.get("abbreviation"),
                       abbr_by_id.get(str(team_id)))
        if p:
            players.append(p)
    if not players and state == "pre":
        # NBA pregame has no competition-level leaders; ESPN puts season leaders per team
        # ("rating" line like "19.8 PPG, 8.8 RPG, 7.6 APG, 0.9 SPG, 0.6 BPG"). One per team, away first.
        for c in competitors:
            c = _d(c)
            leaders = {(_d(g).get("name")): _l(_d(g).get("leaders")) for g in _l(c.get("leaders"))}
            for key in _TEAM_RATING_LEADERS + ("pointsPerGame",):
                if leaders.get(key):
                    p = _performer(_d(leaders[key][0]), None, _d(c.get("team")).get("abbreviation"))
                    if p:
                        if p["line"]:
                            p["line"] = ", ".join(p["line"].split(", ")[:3])
                        players.append(p)
                    break
    if not players:
        return None
    return {"scope": "season" if state == "pre" else "game", "players": players[:3]}
