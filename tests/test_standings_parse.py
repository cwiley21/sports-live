import copy
import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from src.data.standings import STANDINGS_RULES, fetch_standings_raw, parse_standings
from src.data.standings_models import StandingsResponse

FIX = Path(__file__).parent / "fixtures" / "standings"
NOW = datetime(2026, 11, 27, 12, tzinfo=timezone.utc)


def load(name):
    return json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))


def parse(sport, name, **kw):
    return parse_standings(sport, load(name), now=kw.pop("now", NOW), **kw)


def test_nfl_shape_and_cut_line():
    r = parse("nfl", "nfl_standings")
    assert [c.abbreviation for c in r.conferences] == ["AFC", "NFC"]
    for c in r.conferences:
        assert len(c.divisions) == 4
        assert len(c.seeded) == 16
        assert [t.seed for t in c.seeded] == list(range(1, 17))
        assert c.cut_line_after == 7 and c.play_in is None
        assert all(t.zone == ("seed" if t.seed <= 7 else "out") for t in c.seeded)
    teams = [t for c in r.conferences for d in c.divisions for t in d.teams]
    assert all(t.last_ten is None and t.clincher is None for t in teams)
    assert r.has_last_ten is False and r.diff_label == "point"
    assert r.season == 2025 and r.phase == "offseason" and r.chip == "2025 final"
    assert r.regular_season_available is True
    raw = load("nfl_standings")
    e = raw["children"][0]["children"][0]["standings"]["entries"][0]
    pd = next(s for s in e["stats"] if s["name"] == "pointDifferential")["value"]
    assert r.conferences[0].divisions[0].teams[0].diff == int(pd)


def test_nba_play_in_and_total_diff():
    r = parse("nba", "nba_standings")
    assert r.season == 2027
    for c in r.conferences:
        assert c.cut_line_after == 6 and c.play_in == (7, 10)
        zones = {t.seed: t.zone for t in c.seeded}
        assert zones[6] == "seed" and zones[7] == "play_in" and zones[10] == "play_in"
        assert zones[11] == "out"
    teams = [t for c in r.conferences for d in c.divisions for t in d.teams]
    assert r.has_last_ten is True and all(t.last_ten for t in teams)
    assert all(t.clincher is None for t in teams)
    # diff is the season total, not the per-game `differential` (-8.1 for the Nets)
    nets = next(t for t in teams if t.abbreviation == "BKN")
    assert nets.diff == -138 and nets.diff != -8
    assert nets.home == "1-6" and nets.away == "3-7" and nets.streak == "W1"
    assert nets.ties == 0


def test_nba_prior_season_loads():
    r = parse("nba", "nba_standings_2026")
    assert r.season == 2026 and r.phase == "offseason" and r.chip == "2025-26 final"


def test_mlb_clinch_codes_and_run_diff():
    r = parse("mlb", "mlb_standings")
    assert r.diff_label == "run" and r.has_last_ten is True
    assert r.season == 2026 and r.chip == "2026 final"
    assert [c.cut_line_after for c in r.conferences] == [6, 6]
    teams = [t for c in r.conferences for d in c.divisions for t in d.teams]
    assert {"x", "y"} <= {t.clincher for t in teams if t.clincher}
    assert {t.clincher for t in teams} <= {None, "x", "y", "e", "star"}


def test_mlb_clinch_mapping_and_unknown_ignored():
    raw = load("mlb_standings")
    entries = raw["children"][0]["children"][0]["standings"]["entries"]
    expected = {}
    for entry, code, marker in zip(entries, (1, 2, 4, 5, 9), ("x", "y", "e", "star", None)):
        for s in entry["stats"]:
            if s["name"] == "clincher":
                s["value"] = code
        expected[str(entry["team"]["id"])] = marker
    # rows are ordered by record, so compare per team rather than by position
    got = {t.team_id: t.clincher for t in parse_standings("mlb", raw, now=NOW).conferences[0].divisions[0].teams}
    assert got == expected


def test_nfl_clincher_stat_never_surfaces():
    raw = load("nfl_standings")
    for c in raw["children"]:
        for g in c["children"]:
            for e in g["standings"]["entries"]:
                for s in e["stats"]:
                    if s["name"] == "clincher":
                        s["value"] = 2
    r = parse_standings("nfl", raw, now=NOW)
    assert all(t.clincher is None for c in r.conferences for d in c.divisions for t in d.teams)


def test_missing_wins_raises():
    raw = load("nba_standings")
    e = raw["children"][0]["children"][0]["standings"]["entries"][0]
    e["stats"] = [s for s in e["stats"] if s["name"] != "wins"]
    with pytest.raises(ValueError):
        parse_standings("nba", raw, now=NOW)


@pytest.mark.parametrize("bad", [None, [], "x", {}, {"children": []}, {"children": [{"name": "a"}]}])
def test_malformed_payload_raises(bad):
    with pytest.raises(ValueError):
        parse_standings("nfl", bad, now=NOW)


def test_regular_season_unavailable_when_only_postseason_groups():
    raw = copy.deepcopy(load("nfl_standings"))
    for c in raw["children"]:
        for g in c["children"]:
            g["standings"]["seasonType"] = 3
    r = parse_standings("nfl", raw, now=NOW)
    assert r.regular_season_available is False
    assert len(r.conferences[0].seeded) == 16


def test_empty_groups_raise_for_caller_fallback():
    raw = copy.deepcopy(load("mlb_standings"))
    for c in raw["children"]:
        for g in c["children"]:
            g["standings"]["entries"] = []
    with pytest.raises(ValueError):
        parse_standings("mlb", raw, now=NOW)


def test_models_forbid_extra_fields():
    r = parse("mlb", "mlb_standings")
    data = r.model_dump()
    data["bogus"] = 1
    with pytest.raises(ValidationError):
        StandingsResponse(**data)


def test_rules_table():
    assert STANDINGS_RULES["nba"]["play_in"] == (7, 10)
    assert STANDINGS_RULES["nfl"]["cut_line_after"] == 7


@pytest.mark.asyncio
async def test_fetch_uses_explicit_season_and_level():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["q"] = dict(request.url.params)
        seen["host"] = request.url.host
        return httpx.Response(200, json={"children": []})

    def factory(**kwargs):
        return httpx.AsyncClient(transport=httpx.MockTransport(handler))

    await fetch_standings_raw("mlb", 2026, client_factory=factory)
    assert seen["q"] == {"level": "3", "season": "2026"}
    with pytest.raises(ValueError):
        await fetch_standings_raw("nhl", 2026, client_factory=factory)


def test_division_rows_are_ordered_by_record():
    """NBA feeds list division entries out of order; the table must lead with the best record."""
    for sport, name in (("nba", "nba_standings"), ("nfl", "nfl_standings"), ("mlb", "mlb_standings")):
        resp = parse(sport, name)
        for conf in resp.conferences:
            for div in conf.divisions:
                pcts = [t.win_pct for t in div.teams]
                assert pcts == sorted(pcts, reverse=True), (sport, div.name, pcts)
