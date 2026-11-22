"""Offline sanity checks for the captured MLB ESPN fixtures (see fixtures/mlb/README.md)."""
import json
from pathlib import Path

import httpx
import pytest

FIX = Path(__file__).parent / "fixtures" / "mlb"

SUMMARIES = sorted(p.stem for p in FIX.glob("summary_*.json"))
FINALS_WITH_BOX = [
    "summary_final_regular",
    "summary_final_twoway",
    "summary_final_extras",
    "summary_final_postseason",
    "summary_final_spring",
    "summary_tied",
]
ALL_FILES = [
    "summary_final_regular", "summary_final_twoway", "summary_final_extras",
    "summary_final_postseason", "summary_final_spring", "summary_tied", "summary_pre",
    "summary_in_progress", "summary_postponed", "summary_suspended", "scoreboard_day",
    "scoreboard_doubleheader", "roster_team", "teams_list", "core_events_page",
]


def load(name: str) -> dict:
    return json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))


def comp(name: str) -> dict:
    return load(name)["header"]["competitions"][0]


def test_all_fixture_files_present():
    assert len(SUMMARIES) == 10
    for name in ALL_FILES:
        assert (FIX / f"{name}.json").exists(), name


@pytest.mark.parametrize("name", SUMMARIES)
def test_summary_header_shape(name):
    c = comp(name)
    assert len(c["competitors"]) == 2
    for x in c["competitors"]:
        assert x["homeAway"] in ("home", "away")
        assert x["team"]["id"]
        assert x["team"]["abbreviation"]
    assert c["status"]["type"]["name"]


@pytest.mark.parametrize("name", FINALS_WITH_BOX)
def test_final_boxscore_has_athletes(name):
    players = load(name)["boxscore"]["players"]
    assert players
    groups = [g for t in players for g in t["statistics"]]
    assert groups
    assert any(g["athletes"] for g in groups)
    for g in groups:
        assert g["type"] in ("batting", "pitching")
        assert len(g["keys"]) == len(g["labels"])
    assert comp(name)["status"]["type"]["name"] == "STATUS_FINAL"


def test_twoway_player_in_both_groups():
    found = False
    for t in load("summary_final_twoway")["boxscore"]["players"]:
        seen: dict[str, set[str]] = {}
        for g in t["statistics"]:
            for a in g["athletes"]:
                seen.setdefault(a["athlete"]["id"], set()).add(g["type"])
        found = found or any(len(v) > 1 for v in seen.values())
    assert found


def test_extras_has_more_than_nine_linescores():
    assert max(len(x["linescores"]) for x in comp("summary_final_extras")["competitors"]) > 9


def test_tied_scores_equal():
    a, b = (x["score"] for x in comp("summary_tied")["competitors"])
    assert a == b


def test_season_types():
    assert load("summary_final_postseason")["header"]["season"]["type"] == 3
    assert load("summary_final_spring")["header"]["season"]["type"] == 1


def test_non_final_status_samples():
    assert comp("summary_postponed")["status"]["type"]["name"] == "STATUS_POSTPONED"
    assert comp("summary_pre")["status"]["type"]["state"] == "pre"
    assert comp("summary_in_progress")["status"]["type"]["state"] == "in"
    assert "suspend" in json.dumps(comp("summary_suspended")["status"]["type"]).lower()


def test_scoreboard_day_has_was_suspended_event():
    evs = load("scoreboard_day")["events"]
    assert 1 <= len(evs) <= 6
    assert any(e["competitions"][0].get("wasSuspended") for e in evs)


def test_doubleheader_same_team_pair_distinct_ids():
    evs = load("scoreboard_doubleheader")["events"]
    assert len(evs) == 2
    pairs = [frozenset(c["team"]["id"] for c in e["competitions"][0]["competitors"]) for e in evs]
    assert pairs[0] == pairs[1]
    assert evs[0]["id"] != evs[1]["id"]


def test_teams_roster_core_shapes():
    teams = load("teams_list")["sports"][0]["leagues"][0]["teams"]
    assert len(teams) == 30
    roster = load("roster_team")
    assert all("items" in g for g in roster["athletes"])
    core = load("core_events_page")
    assert core["pageCount"] > 1 and len(core["items"]) <= 5


def test_readme_mentions_every_fixture_and_status():
    text = (FIX / "README.md").read_text(encoding="utf-8")
    assert len(text.splitlines()) >= 40
    for name in ALL_FILES:
        assert f"{name}.json" in text, name
    assert "STATUS_FINAL" in text and "SYNTHETIC" in text and "MLB club team ids" in text


def test_network_is_blocked_by_default():
    with pytest.raises(RuntimeError, match="network blocked"):
        httpx.get("http://example.invalid/")
