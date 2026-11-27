"""Bracket builder and collector tests on recorded per-day ESPN scoreboard fixtures (no network)."""
import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from src.data import standings_bracket as sb
from src.data.standings_models import BracketResponse

FIX = Path(__file__).parent / "fixtures" / "standings" / "bracket"
NOW = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)


def load(*names):
    events = []
    for n in names:
        events.extend(json.loads((FIX / f"{n}.json").read_text())["events"])
    return events


def build(sport, *names, season=2026):
    return sb.build_bracket(sport, season, load(*names), NOW, "chip", "offseason")


def rounds(resp):
    return {r.name: r for r in resp.rounds}


def matchups(r):
    return [m for g in r.groups for m in g.matchups]


# ---- MLB

MLB_DAYS = ("mlb_20260930", "mlb_20261001", "mlb_20261007", "mlb_20261012", "mlb_20261027", "mlb_20261028")


def test_mlb_round_order_and_series_grouping():
    resp = build("mlb", *MLB_DAYS)
    assert [r.name for r in resp.rounds] == [
        "Wild Card", "Division Series", "League Championship Series", "World Series"
    ]
    assert [r.order for r in resp.rounds] == [1, 2, 3, 4]
    ws = matchups(rounds(resp)["World Series"])
    assert len(ws) == 1  # games 4 and 5 are one series
    assert ws[0].status == "series_final"
    assert ws[0].status_text == "MIL wins 4-1"
    assert resp.champion_team_id == next(t.team_id for t in ws[0].teams if t.winner)
    BracketResponse.model_validate(resp.model_dump())


def test_mlb_wild_card_series_are_per_pair_with_league_labels():
    resp = build("mlb", "mlb_20260930", "mlb_20261001")
    wc = rounds(resp)["Wild Card"]
    assert {g.label for g in wc.groups} == {"AL", "NL"}
    texts = sorted(m.status_text for m in matchups(wc))
    assert texts == ["ATL wins 2-1", "CHW wins 2-0", "NYY wins 2-0", "SD wins 2-0"]
    assert all(m.status == "series_final" for m in matchups(wc))


def test_mlb_in_progress_series_text():
    resp = build("mlb", "mlb_20261012")
    texts = sorted(m.status_text for m in matchups(rounds(resp)["League Championship Series"]))
    assert texts == ["CLE leads 1-0", "MIL leads 2-0"] or all(" leads " in t for t in texts)
    assert resp.champion_team_id is None


# ---- NBA

def test_nba_rounds_labels_and_play_in_isolation():
    resp = build("nba", "nba_20260414", "nba_20260415", "nba_20260419", "nba_20260420", "nba_20260605", "nba_20260610")
    assert [r.name for r in resp.rounds] == ["First Round", "NBA Finals"]
    assert len(resp.play_in) == 4
    assert all("Play-In" not in m.id for m in resp.play_in)
    play_in_ids = {m.id for m in resp.play_in}
    assert not play_in_ids & {m.id for r in resp.rounds for m in matchups(r)}
    first = rounds(resp)["First Round"]
    assert {g.label for g in first.groups} == {"East", "West"}
    finals = matchups(rounds(resp)["NBA Finals"])
    assert len(finals) == 1
    assert finals[0].status == "series_in_progress"
    assert finals[0].status_text == "NY leads 3-1"
    assert [t.score for t in finals[0].teams] in ([3, 1], [1, 3])
    assert resp.champion_team_id is None


def test_nba_series_across_days_is_one_matchup():
    events = load("nba_20260418", "nba_20260419", "nba_20260420", "nba_20260422")
    pairs = {frozenset(c["id"] for c in e["competitions"][0]["competitors"]) for e in events}
    assert len(pairs) < len(events)  # at least one series spans both days
    resp = sb.build_bracket("nba", 2026, events, NOW, "chip", "postseason")
    ms = matchups(rounds(resp)["First Round"])
    assert len(ms) == len(pairs)
    assert len({m.id for m in ms}) == len(ms)


def test_play_in_only_events_make_no_rounds():
    resp = build("nba", "nba_20260414", "nba_20260415")
    assert resp.rounds == []
    assert len(resp.play_in) == 4
    assert all(m.status == "final" and m.status_text == "Final" for m in resp.play_in)


# ---- NFL

def test_nfl_single_elimination_rounds_and_pro_bowl_dropped():
    resp = build("nfl", "nfl_20260110", "nfl_20260111", "nfl_20260117", "nfl_20260203", "nfl_20260208", season=2025)
    names = [r.name for r in resp.rounds]
    assert names == ["Wild Card", "Divisional", "Super Bowl"]
    assert len(matchups(rounds(resp)["Wild Card"])) == 5
    assert {g.label for g in rounds(resp)["Wild Card"].groups} == {"AFC", "NFC"}
    all_ids = {m.id for r in resp.rounds for m in matchups(r)}
    assert "401831718" not in all_ids  # Pro Bowl Games
    sb_match = matchups(rounds(resp)["Super Bowl"])[0]
    assert sb_match.status == "final" and sb_match.status_text == "Final"
    assert sum(t.winner for t in sb_match.teams) == 1
    assert resp.champion_team_id == next(t.team_id for t in sb_match.teams if t.winner)


def test_nfl_scheduled_game_uses_et_text():
    events = load("nfl_20260117")
    for ev in events:
        comp = ev["competitions"][0]
        comp["status"] = {"type": {"state": "pre", "completed": False}}
        for c in comp["competitors"]:
            c["score"] = "0"
            c["winner"] = False
    events[0]["date"] = "2026-01-18T01:15Z"  # Sat 8:15 PM ET
    resp = sb.build_bracket("nfl", 2025, events, NOW, "chip", "postseason")
    texts = {m.start_time: m.status_text for m in matchups(rounds(resp)["Divisional"])}
    assert texts["2026-01-18T01:15Z"] == "Sat 8:15 PM ET"
    assert all(m.status == "scheduled" for m in matchups(rounds(resp)["Divisional"]))
    assert all(t.score is None for m in matchups(rounds(resp)["Divisional"]) for t in m.teams)


# ---- drop and de-dup rules

def test_non_playoff_events_dropped():
    resp = build("mlb", "mlb_20260915")
    assert resp.rounds == [] and resp.play_in == []


def test_empty_headline_dropped_for_non_nfl():
    events = load("mlb_20261028")
    events[0]["competitions"][0]["notes"] = []
    resp = sb.build_bracket("mlb", 2026, events, NOW, "chip", "offseason")
    assert resp.rounds == []


def test_duplicate_event_ids_collapse():
    day = load("nfl_20260110", "nfl_20260111")
    resp = sb.build_bracket("nfl", 2025, day + day, NOW, "chip", "offseason")
    assert len(matchups(rounds(resp)["Wild Card"])) == 5


def test_malformed_event_raises():
    events = load("nfl_20260110")
    events[0]["competitions"][0]["competitors"] = events[0]["competitions"][0]["competitors"][:1]
    with pytest.raises(ValueError):
        sb.build_bracket("nfl", 2025, events, NOW, "chip", "offseason")


def test_unknown_round_label_used_as_is_before_final():
    events = load("mlb_20261012", "mlb_20261028")
    events[0]["competitions"][0]["notes"] = [{"headline": "Mystery Round - Game 1"}]
    resp = sb.build_bracket("mlb", 2026, events, NOW, "chip", "offseason")
    assert [r.name for r in resp.rounds][-1] == "World Series"
    assert "Mystery Round" in [r.name for r in resp.rounds]


# ---- ET dates

def test_et_dates_boundary():
    # 2026-01-11T01:00Z is still Jan 10 in Eastern time
    days = sb.et_dates("2026-01-11T01:00Z", "2026-01-12T05:00Z", NOW)
    assert [d.isoformat() for d in days] == ["2026-01-10", "2026-01-11", "2026-01-12"]


def test_et_dates_clamped_to_now():
    now = datetime(2026, 1, 12, 15, 0, tzinfo=timezone.utc)
    days = sb.et_dates("2026-01-10T17:00Z", "2026-02-12T00:00Z", now)
    assert days[0].isoformat() == "2026-01-10" and days[-1].isoformat() == "2026-01-12"
    assert sb.et_dates("2026-03-01T00:00Z", "2026-03-05T00:00Z", now) == []


# ---- collector

def _factory(seen, by_date, fail_on=None):
    def handler(request):
        params = dict(request.url.params)
        seen.append(params)
        d = params["dates"]
        if d == fail_on:
            return httpx.Response(500, json={})
        return httpx.Response(200, json={"events": by_date.get(d, [])})

    def factory(**kw):
        return httpx.AsyncClient(transport=httpx.MockTransport(handler))

    return factory


async def test_collector_one_request_per_et_day_only_dates_param():
    jan10 = load("nfl_20260110")
    jan11 = load("nfl_20260111")
    # the boundary game is served on both adjacent days: it must collapse
    by_date = {"20260110": jan10, "20260111": jan11 + jan10[:1], "20260203": load("nfl_20260203")}
    seen = []
    events = await sb.collect_postseason_events(
        "nfl", [("2026-01-10T12:00:00+00:00", "2026-01-11T20:00:00+00:00")], NOW,
        client_factory=_factory(seen, by_date),
    )
    assert sorted(p["dates"] for p in seen) == ["20260110", "20260111"]
    for p in seen:
        assert set(p) == {"dates"}
        assert "seasontype" not in p and "-" not in p["dates"]
    assert len(events) == 5
    assert len({e["id"] for e in events}) == 5


async def test_collector_drops_non_playoff_types_and_unions_windows():
    seen = []
    by_date = {"20260915": load("mlb_20260915"), "20261028": load("mlb_20261028")}
    events = await sb.collect_postseason_events(
        "mlb",
        [("2026-09-15T12:00:00+00:00", "2026-09-15T12:00:00+00:00"),
         ("2026-09-15T12:00:00+00:00", "2026-09-16T04:00:00+00:00"),
         ("2026-10-28T12:00:00+00:00", "2026-10-28T20:00:00+00:00")],
        NOW, client_factory=_factory(seen, by_date),
    )
    assert sorted(p["dates"] for p in seen) == ["20260915", "20260916", "20261028"] or len(seen) == 3
    assert [e["id"] for e in events] == [load("mlb_20261028")[0]["id"]]


async def test_collector_day_failure_raises():
    with pytest.raises(httpx.HTTPStatusError):
        await sb.collect_postseason_events(
            "nba", [("2026-04-14T12:00:00+00:00", "2026-04-16T12:00:00+00:00")], NOW,
            client_factory=_factory([], {}, fail_on="20260415"),
        )


async def test_collector_concurrency_is_bounded():
    state = {"cur": 0, "max": 0}
    import asyncio

    class T(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            state["cur"] += 1
            state["max"] = max(state["max"], state["cur"])
            await asyncio.sleep(0.01)
            state["cur"] -= 1
            return httpx.Response(200, json={"events": []})

    await sb.collect_postseason_events(
        "mlb", [("2026-10-01T12:00:00+00:00", "2026-10-20T12:00:00+00:00")], NOW,
        client_factory=lambda **kw: httpx.AsyncClient(transport=T()),
    )
    assert 1 < state["max"] <= sb.CONCURRENCY


def test_postseason_windows_from_seasons():
    seasons = [{"year": 2027, "types": [
        {"abbreviation": "playin", "startDate": "2027-04-12T07:00Z", "endDate": "2027-04-17T06:59Z"},
        {"abbreviation": "post", "startDate": "2027-04-17T07:00Z", "endDate": "2027-06-26T06:59Z"},
        {"abbreviation": "reg", "startDate": "2026-10-01T07:00Z", "endDate": "2027-04-12T06:59Z"},
    ]}]
    w = sb.postseason_windows(seasons, 2027)
    assert len(w) == 2 and sb.postseason_windows(seasons, 1999) == []
