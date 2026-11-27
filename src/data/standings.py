"""ESPN standings: fetch, strict normalisation, seeds/cut lines and season phase detection.

parse_standings and detect_phase are pure (inject `now`); fetch_standings_raw is the only
function that touches the network, through the shared ESPN transport.
"""
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from src.config.settings import settings
from src.data.standings_models import (
    StandingsConference,
    StandingsDivision,
    StandingsResponse,
    StandingsTeam,
)
from src.providers.espn.transport import get_json

SPORTS = ("nfl", "nba", "mlb")

# Shared with the API layer (plan 03) and tests.
STANDINGS_RULES: dict[str, dict[str, Any]] = {
    "nfl": {"cut_line_after": 7, "play_in": None, "diff_label": "point", "clinch_markers": False},
    "nba": {"cut_line_after": 6, "play_in": (7, 10), "diff_label": "point", "clinch_markers": False},
    "mlb": {"cut_line_after": 6, "play_in": None, "diff_label": "run", "clinch_markers": True},
}

# MLB stat `clincher` value -> marker. Unknown codes are ignored; NFL and NBA never get markers.
_MLB_CLINCH = {1: "x", 2: "y", 4: "e", 5: "star"}


def _url_for(sport: str) -> str:
    urls = {
        "nfl": settings.espn_nfl_standings_url,
        "nba": settings.espn_nba_standings_url,
        "mlb": settings.espn_mlb_standings_url,
    }
    return urls[sport]


async def fetch_standings_raw(sport: str, season: int, *, client_factory: Optional[Callable] = None) -> Any:
    """GET the ESPN standings feed for an explicit season (never relies on the feed default)."""
    if sport not in SPORTS:
        raise ValueError("unsupported sport")
    season = int(season)
    return await get_json(
        _url_for(sport), params={"level": 3, "season": season}, client_factory=client_factory
    )


# ---------------------------------------------------------------- phase detection

def _dt(value: Any) -> datetime:
    text = str(value).replace("Z", "+00:00")
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _windows(season: dict) -> dict[str, tuple[datetime, datetime]]:
    out: dict[str, tuple[datetime, datetime]] = {}
    for t in season.get("types") or []:
        abbr = t.get("abbreviation")
        if abbr and t.get("startDate") and t.get("endDate"):
            out[abbr] = (_dt(t["startDate"]), _dt(t["endDate"]))
    return out


def _season_state(season: dict, now: datetime) -> str:
    """One of: before, pre, in_season, postseason, final."""
    w = _windows(season)
    reg, post = w.get("reg"), w.get("post")
    if reg is None or post is None:
        return "before"
    start = w["pre"][0] if "pre" in w else reg[0]
    if now < start:
        return "before"
    if now >= post[1]:
        return "final"
    post_start = min(post[0], w["playin"][0]) if "playin" in w else post[0]
    if now >= post_start:
        return "postseason"
    if now >= reg[0]:
        return "in_season"
    return "pre"


def _chip(sport: str, year: int, phase: str) -> str:
    label = f"{year - 1}-{str(year)[2:]}" if sport == "nba" else str(year)
    if phase == "postseason":
        return f"{label} playoffs"
    if phase == "in_season":
        return f"{label} season"
    return f"{label} final"


def _valid_seasons(seasons: Any) -> list[dict]:
    if not isinstance(seasons, list):
        raise ValueError("seasons missing")
    out = [s for s in seasons if isinstance(s, dict) and isinstance(s.get("year"), int)]
    if not out:
        raise ValueError("no usable seasons")
    return sorted(out, key=lambda s: s["year"], reverse=True)


def detect_phase(sport: str, seasons: Any, now: datetime) -> tuple[str, int, str]:
    """Return (phase, season_year, chip) from ESPN season windows. Independent of the standings
    groups, so it still works when the default feed has empty groups (spring-training flip)."""
    ordered = _valid_seasons(seasons)
    states = [(s, _season_state(s, now)) for s in ordered]
    for s, state in states:
        if state in ("in_season", "postseason"):
            return state, s["year"], _chip(sport, s["year"], state)
    for s, state in states:  # latest completed season
        if state == "final":
            return "offseason", s["year"], _chip(sport, s["year"], "offseason")
    year = ordered[-1]["year"]  # nothing completed yet: oldest known season
    return "offseason", year, _chip(sport, year, "offseason")


def _phase_for_year(sport: str, seasons: Any, year: int, now: datetime) -> tuple[str, int, str]:
    for s in _valid_seasons(seasons):
        if s["year"] == year:
            state = _season_state(s, now)
            phase = state if state in ("in_season", "postseason") else "offseason"
            return phase, year, _chip(sport, year, phase)
    return detect_phase(sport, seasons, now)


# ---------------------------------------------------------------- parsing

def _stats(entry: dict) -> dict[str, dict]:
    return {s["name"]: s for s in entry.get("stats") or [] if isinstance(s, dict) and "name" in s}


def _num(stats: dict, name: str) -> Optional[float]:
    s = stats.get(name)
    if not s or s.get("value") is None:
        return None
    return float(s["value"])


def _disp(stats: dict, name: str) -> Optional[str]:
    s = stats.get(name)
    if not s:
        return None
    v = s.get("displayValue")
    return str(v) if v not in (None, "") else None


def _team(sport: str, entry: dict) -> StandingsTeam:
    t = entry["team"]
    st = _stats(entry)
    wins, losses = _num(st, "wins"), _num(st, "losses")
    if wins is None or losses is None:
        raise ValueError("entry missing wins/losses")
    played = wins + losses
    win_pct = _num(st, "winPercent")
    if win_pct is None:
        win_pct = wins / played if played else 0.0
    seed = _num(st, "playoffSeed")
    diff = _num(st, "pointDifferential")
    clincher = None
    if STANDINGS_RULES[sport]["clinch_markers"]:
        code = _num(st, "clincher")
        clincher = _MLB_CLINCH.get(int(code)) if code is not None else None
    logos = t.get("logos") or []
    return StandingsTeam(
        team_id=str(t["id"]),
        abbreviation=t["abbreviation"],
        name=t.get("displayName") or t["name"],
        short_name=t.get("shortDisplayName") or t["name"],
        logo=logos[0].get("href") if logos and isinstance(logos[0], dict) else None,
        seed=int(seed) if seed is not None else None,
        wins=int(wins),
        losses=int(losses),
        ties=int(_num(st, "ties") or 0),
        win_pct=win_pct,
        games_behind=_num(st, "gamesBehind") or 0.0,
        home=_disp(st, "Home"),
        away=_disp(st, "Road"),
        diff=int(diff) if diff is not None else None,
        streak=_disp(st, "streak"),
        last_ten=_disp(st, "Last Ten Games"),
        clincher=clincher,
    )


def _zone(sport: str, seed: Optional[int]) -> Optional[str]:
    if seed is None:
        return None
    rules = STANDINGS_RULES[sport]
    if seed <= rules["cut_line_after"]:
        return "seed"
    if rules["play_in"] and rules["play_in"][0] <= seed <= rules["play_in"][1]:
        return "play_in"
    return "out"


def _groups(conf: dict) -> list[dict]:
    kids = conf.get("children")
    if kids:
        return kids
    if isinstance(conf.get("standings"), dict):
        return [conf]  # flat conference with no divisions
    raise ValueError("conference has no standings")


def parse_standings(
    sport: str,
    raw: Any,
    *,
    season_override: Optional[int] = None,
    now: Optional[datetime] = None,
) -> StandingsResponse:
    """Normalise an ESPN standings payload. Raises ValueError on any malformed shape."""
    if sport not in SPORTS:
        raise ValueError("unsupported sport")
    if not isinstance(raw, dict) or not isinstance(raw.get("children"), list) or not raw["children"]:
        raise ValueError("malformed standings payload")
    now = now or datetime.now(timezone.utc)
    try:
        return _parse(sport, raw, season_override, now)
    except (KeyError, TypeError, AttributeError, IndexError) as exc:
        raise ValueError(f"malformed standings payload: {type(exc).__name__}") from exc


def _parse(sport: str, raw: dict, season_override: Optional[int], now: datetime) -> StandingsResponse:
    rules = STANDINGS_RULES[sport]
    conferences: list[StandingsConference] = []
    season_years: list[int] = []
    season_types: list[int] = []
    for conf in raw["children"]:
        divisions: list[StandingsDivision] = []
        for grp in _groups(conf):
            standing = grp["standings"]
            if standing.get("season") is not None:
                season_years.append(int(standing["season"]))
            if standing.get("seasonType") is not None:
                season_types.append(int(standing["seasonType"]))
            # ESPN's entry order is not guaranteed to be the division order (NBA feeds arrive unsorted), so the
            # division table is ordered by record: win percentage, then games behind, then seed.
            teams = sorted((_team(sport, e) for e in standing["entries"]),
                           key=lambda t: (-t.win_pct, t.games_behind, t.seed is None, t.seed or 0))
            for tm in teams:
                tm.zone = _zone(sport, tm.seed)
            divisions.append(
                StandingsDivision(name=grp["name"], abbreviation=grp.get("abbreviation"), teams=teams)
            )
        all_teams = [tm for d in divisions for tm in d.teams]
        seeded = sorted(all_teams, key=lambda x: (x.seed is None, x.seed or 0, -x.win_pct))
        conferences.append(
            StandingsConference(
                name=conf["name"],
                abbreviation=conf.get("abbreviation"),
                divisions=divisions,
                seeded=seeded,
                cut_line_after=rules["cut_line_after"],
                play_in=rules["play_in"],
            )
        )
    if not any(d.teams for c in conferences for d in c.divisions):
        raise ValueError("standings contain no teams")
    if season_override is not None:
        year = int(season_override)
    elif season_years:
        year = season_years[0]
    else:
        raise ValueError("standings season missing")
    phase, year, chip = _phase_for_year(sport, raw.get("seasons"), year, now)
    return StandingsResponse(
        sport=sport,
        season=year,
        phase=phase,
        chip=chip,
        diff_label=rules["diff_label"],
        has_last_ten=any(tm.last_ten for c in conferences for d in c.divisions for tm in d.teams),
        conferences=conferences,
        updated_at=now.astimezone(timezone.utc).isoformat(),
        regular_season_available=2 in season_types,
    )
