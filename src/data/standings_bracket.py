"""Postseason bracket for the Leagues page, built from ESPN site scoreboard games.

ESPN only supports `dates=YYYYMMDD` (one US Eastern day) on the site scoreboard: `seasontype`
is silently ignored and date ranges return 400. The collector therefore issues one request per
day with bounded concurrency; `build_bracket` is pure and takes the collected events.
"""
import asyncio
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Iterable, Optional
from zoneinfo import ZoneInfo

from src.config.settings import settings
from src.data.standings import _valid_seasons, _windows
from src.data.standings_models import (
    BracketGroup,
    BracketMatchup,
    BracketResponse,
    BracketRound,
    BracketTeam,
)
from src.providers.espn.transport import get_json

ET = ZoneInfo("America/New_York")
PLAYOFF_TYPES = (3, 5)
PLAY_IN_TYPE = 5
CONCURRENCY = 5

# (name, order) per sport; the highest order is the final.
_NFL_ROUNDS = {1: ("Wild Card", 1), 2: ("Divisional", 2), 3: ("Conference Championship", 3), 5: ("Super Bowl", 4)}
_MLB_ROUNDS = {
    "WC": ("Wild Card", 1),
    "DS": ("Division Series", 2),
    "CS": ("League Championship Series", 3),
    "WS": ("World Series", 4),
}
_NBA_ROUNDS = {
    "R1": ("First Round", 1),
    "R2": ("Conference Semifinals", 2),
    "R3": ("Conference Finals", 3),
    "R4": ("NBA Finals", 4),
}
_FINAL_ROUND = {"nfl": "Super Bowl", "nba": "NBA Finals", "mlb": "World Series"}


def _scoreboard_url(sport: str) -> str:
    return {
        "nfl": settings.espn_scoreboard_url,
        "nba": settings.espn_nba_scoreboard_url,
        "mlb": settings.espn_mlb_scoreboard_url,
    }[sport]


def _parse_dt(value: Any) -> datetime:
    dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


# ---------------------------------------------------------------- collection

def postseason_windows(seasons: Any, year: int) -> list[tuple[str, str]]:
    """(start, end) ISO windows of the play-in and postseason types for a season year."""
    for s in _valid_seasons(seasons):
        if s["year"] == year:
            w = _windows(s)
            return [
                (w[k][0].isoformat(), w[k][1].isoformat()) for k in ("playin", "post") if k in w
            ]
    return []


def et_dates(start_iso: str, end_iso: str, now: datetime) -> list[date]:
    """Inclusive US Eastern calendar dates from start to end, clamped to `now`."""
    start = _parse_dt(start_iso).astimezone(ET).date()
    end_dt = min(_parse_dt(end_iso), now.astimezone(timezone.utc))
    end = end_dt.astimezone(ET).date()
    out: list[date] = []
    d = start
    while d <= end:
        out.append(d)
        d += timedelta(days=1)
    return out


async def collect_postseason_events(
    sport: str,
    windows: Iterable[tuple[str, str]],
    now: datetime,
    *,
    client_factory: Optional[Callable] = None,
) -> list[dict]:
    """One scoreboard request per ET day, concurrency capped; failures raise (caller serves stale)."""
    if sport not in _FINAL_ROUND:
        raise ValueError("unsupported sport")
    days: set[date] = set()
    for start, end in windows:
        days.update(et_dates(start, end, now))
    url = _scoreboard_url(sport)
    sem = asyncio.Semaphore(CONCURRENCY)

    async def fetch(day: date) -> Any:
        async with sem:
            return await get_json(url, params={"dates": day.strftime("%Y%m%d")}, client_factory=client_factory)

    tasks = [asyncio.ensure_future(fetch(d)) for d in sorted(days)]
    try:
        payloads = await asyncio.gather(*tasks)
    except BaseException:
        for t in tasks:
            t.cancel()
        raise

    seen: set[str] = set()
    events: list[dict] = []
    for payload in payloads:
        if not isinstance(payload, dict) or not isinstance(payload.get("events"), list):
            raise ValueError("malformed scoreboard payload")
        for ev in payload["events"]:
            if not isinstance(ev, dict) or "id" not in ev:
                raise ValueError("malformed scoreboard event")
            if _season_type(ev) not in PLAYOFF_TYPES:
                continue
            eid = str(ev["id"])
            if eid in seen:
                continue
            seen.add(eid)
            events.append(ev)
    return events


# ---------------------------------------------------------------- helpers

def _season_type(ev: dict) -> Optional[int]:
    t = (ev.get("season") or {}).get("type")
    return t if isinstance(t, int) else None


def _comp(ev: dict) -> dict:
    comps = ev.get("competitions")
    if not isinstance(comps, list) or not comps or not isinstance(comps[0], dict):
        raise ValueError("event without competition")
    return comps[0]


def _headline(comp: dict) -> str:
    notes = comp.get("notes") or []
    if notes and isinstance(notes[0], dict):
        return str(notes[0].get("headline") or "").strip()
    return ""


def _state(comp: dict) -> str:
    st = ((comp.get("status") or {}).get("type") or {})
    if st.get("completed") is True:
        return "post"
    return st.get("state") or "pre"


def et_text(iso: Any) -> Optional[str]:
    """'Sat 8:15 PM ET' for a scheduled game, None when the date does not parse."""
    try:
        dt = _parse_dt(iso).astimezone(ET)
    except (TypeError, ValueError):
        return None
    hour = dt.hour % 12 or 12
    return f"{dt:%a} {hour}:{dt:%M} {'AM' if dt.hour < 12 else 'PM'} ET"


def _int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _seed(c: dict) -> Optional[int]:
    seed = _int(c.get("seed"))
    if seed is not None:
        return seed
    rank = c.get("curatedRank")
    rank = _int(rank.get("current") if isinstance(rank, dict) else rank)
    return rank if rank is not None and 1 <= rank <= 16 else None


def _team(c: dict, *, score: Optional[int], winner: bool) -> BracketTeam:
    team = c.get("team") or {}
    logos = team.get("logos") or []
    logo = team.get("logo") or (logos[0].get("href") if logos and isinstance(logos[0], dict) else None)
    return BracketTeam(
        team_id=str(c.get("id") or team["id"]),
        abbreviation=str(team["abbreviation"]),
        logo=logo,
        seed=_seed(c),
        score=score,
        winner=winner,
    )


def _competitors(comp: dict) -> list[dict]:
    cs = comp.get("competitors")
    if not isinstance(cs, list) or len(cs) != 2:
        raise ValueError("expected two competitors")
    return sorted(cs, key=lambda c: 0 if c.get("homeAway") == "home" else 1)  # home first


# ---------------------------------------------------------------- round classification

def _classify(sport: str, ev: dict, comp: dict) -> Optional[tuple[str, float, Optional[str]]]:
    """(round name, order, group label) or None to drop the event."""
    head = _headline(comp)
    if sport == "nfl":
        if "pro bowl" in head.lower():
            return None
        week = _int((ev.get("week") or {}).get("number"))
        label = head.split(" ", 1)[0] if head[:3] in ("AFC", "NFC") else None
        if week in _NFL_ROUNDS:
            name, order = _NFL_ROUNDS[week]
            return name, order, label
        if not head:
            return None
        return head, 3.5, label
    if not head:
        return None
    if sport == "mlb":
        m = re.match(r"^(AL|NL)?(WC|DS|CS)\b", head)
        if m:
            name, order = _MLB_ROUNDS[m.group(2)]
            return name, order, m.group(1)
        if head.startswith("World Series"):
            name, order = _MLB_ROUNDS["WS"]
            return name, order, None
        return re.split(r"\s+-\s+Game\b", head)[0], 3.5, None
    # nba
    rest = re.split(r"\s+-\s+Game\b", head)[0]
    if rest.startswith("NBA Finals"):
        name, order = _NBA_ROUNDS["R4"]
        return name, order, None
    m = re.match(r"^(East|West)\s+(.+)$", rest)
    label, body = (m.group(1), m.group(2)) if m else (None, rest)
    low = body.lower()
    if "1st round" in low or "first round" in low:
        key = "R1"
    elif "semifinal" in low:
        key = "R2"
    elif "finals" in low:
        key = "R3"
    else:
        return rest, 3.5, label
    name, order = _NBA_ROUNDS[key]
    return name, order, label


# ---------------------------------------------------------------- matchups

def _game_matchup(ev: dict, comp: dict) -> BracketMatchup:
    state = _state(comp)
    cs = _competitors(comp)
    teams = [
        _team(c, score=_int(c.get("score")) if state != "pre" else None, winner=bool(c.get("winner")) and state == "post")
        for c in cs
    ]
    start = ev.get("date")
    if state == "post":
        status, text = "final", "Final"
    elif state == "in":
        detail = ((comp.get("status") or {}).get("type") or {}).get("detail")
        status, text = "in_progress", str(detail or "In progress")
    else:
        status, text = "scheduled", et_text(start) or "Upcoming"
    return BracketMatchup(id=str(ev["id"]), teams=teams, status=status, status_text=text, start_time=start)


def _series_matchup(events: list[dict]) -> BracketMatchup:
    events = sorted(events, key=lambda e: _parse_dt(e["date"]))
    first, last = events[0], events[-1]
    comp_first, comp_last = _comp(first), _comp(last)
    series = comp_last.get("series")
    if not isinstance(series, dict):
        raise ValueError("series event without series data")
    wins = {str(x["id"]): int(x.get("wins") or 0) for x in series.get("competitors") or []}
    cs = _competitors(comp_first)
    ids = [str(c.get("id") or c["team"]["id"]) for c in cs]
    w = [wins.get(i, 0) for i in ids]
    total = _int(series.get("totalCompetitions")) or 0
    done = bool(series.get("completed")) or (total > 0 and max(w) >= total // 2 + 1)
    lead = max(range(2), key=lambda i: w[i])
    teams = [
        _team(c, score=w[i], winner=done and w[i] == max(w) and w[0] != w[1])
        for i, c in enumerate(cs)
    ]
    abbr = teams[lead].abbreviation
    hi, lo = max(w), min(w)
    if w[0] == 0 and w[1] == 0 and _state(comp_last) == "pre":
        status, text = "scheduled", et_text(last.get("date")) or "Upcoming"
    elif done:
        status, text = "series_final", f"{abbr} wins {hi}-{lo}"
    elif w[0] == w[1]:
        status, text = "series_in_progress", f"Tied {hi}-{lo}"
    else:
        status, text = "series_in_progress", f"{abbr} leads {hi}-{lo}"
    return BracketMatchup(id=str(first["id"]), teams=teams, status=status, status_text=text, start_time=last.get("date"))


# ---------------------------------------------------------------- builder

def build_bracket(
    sport: str, season: int, events: Iterable[dict], now: datetime, chip: str, phase: str
) -> BracketResponse:
    """Pure: normalised ESPN postseason events -> bracket rounds, play-in block and champion."""
    if sport not in _FINAL_ROUND:
        raise ValueError("unsupported sport")
    seen: set[str] = set()
    play_in_events: list[dict] = []
    # (name, order) -> label -> key -> [events]
    rounds: dict[tuple[str, float], dict[Optional[str], dict[Any, list[dict]]]] = {}
    first_date: dict[tuple[str, float], datetime] = {}
    for ev in events:
        eid = str(ev["id"])
        if eid in seen:
            continue
        seen.add(eid)
        stype = _season_type(ev)
        if stype not in PLAYOFF_TYPES:
            continue
        comp = _comp(ev)
        if stype == PLAY_IN_TYPE:
            if sport == "nba" and _headline(comp):
                play_in_events.append(ev)
            continue
        cls = _classify(sport, ev, comp)
        if cls is None:
            continue
        name, order, label = cls
        cs = _competitors(comp)
        pair = frozenset(str(c.get("id") or c["team"]["id"]) for c in cs)
        key: Any = pair if sport in ("nba", "mlb") else eid
        rk = (name, order)
        rounds.setdefault(rk, {}).setdefault(label, {}).setdefault(key, []).append(ev)
        d = _parse_dt(ev["date"])
        first_date[rk] = min(first_date.get(rk, d), d)

    ordered = sorted(rounds, key=lambda k: (k[1], first_date[k]))
    built: list[BracketRound] = []
    for idx, rk in enumerate(ordered, start=1):
        groups: list[BracketGroup] = []
        for label in sorted(rounds[rk], key=lambda x: (x is None, x or "")):
            matchups = []
            for evs in rounds[rk][label].values():
                if sport == "nfl":
                    matchups.append(_game_matchup(evs[0], _comp(evs[0])))
                else:
                    matchups.append(_series_matchup(evs))
            matchups.sort(key=lambda m: m.start_time or "")
            groups.append(BracketGroup(label=label, matchups=matchups))
        built.append(BracketRound(name=rk[0], order=idx, groups=groups))

    play_in = [
        _game_matchup(e, _comp(e)) for e in sorted(play_in_events, key=lambda e: _parse_dt(e["date"]))
    ]

    champion: Optional[str] = None
    if built and built[-1].name == _FINAL_ROUND[sport]:
        final = [m for g in built[-1].groups for m in g.matchups]
        if len(final) == 1 and final[0].status in ("final", "series_final"):
            champion = next((t.team_id for t in final[0].teams if t.winner), None)

    return BracketResponse(
        sport=sport,  # type: ignore[arg-type]
        season=season,
        phase=phase,  # type: ignore[arg-type]
        chip=chip,
        rounds=built,
        play_in=play_in,
        champion_team_id=champion,
        updated_at=now.astimezone(timezone.utc).isoformat(),
    )
