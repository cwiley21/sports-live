"""Pure drive builders: ESPN summary fixture parsing and stored-play grouping."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace as NS

from src.analytics.nfl import drive_queries as dq

FIX = Path(__file__).parent / "fixtures" / "ingest" / "nfl_summary_final.json"
CLOSED = set(dq.PLAY_TYPES)


def summary():
    return json.loads(FIX.read_text(encoding="utf-8"))


def test_final_fixture_two_drives_sixteen_source_plays():
    drives, source_plays = dq.drives_from_espn_summary(summary())
    assert len(drives) == 2 and source_plays == 16
    d0, d1 = drives
    assert d0["start_yardline_100"] == 76 and d0["team"] == "DAL" and d1["team"] == "TB"
    assert d1["start_yardline_100"] == 88 and d0["start_qtr"] == 4
    # non-snap plays (two-minute warning, 2 timeouts, end of game) are excluded: 16 - 4
    assert sum(len(d["plays"]) for d in drives) == 12
    assert d0["plays_n"] == 7 and d1["plays_n"] == 4  # offensivePlays, not len(plays)
    assert d0["result"] == "Interception" and d1["result"] == "End of Game"
    assert d0["yards"] == 52 and d0["is_score"] is False


def test_interception_switches_possession_team():
    summ = summary()
    assert {d["team"]["id"] for d in summ["drives"]["previous"]} == {"6", "27"}
    drives, _ = dq.drives_from_espn_summary(summ)
    assert [d["team"] for d in drives] == ["DAL", "TB"]
    assert any(p["is_turnover"] for p in drives[0]["plays"])


def test_closed_play_type_set_and_mapping():
    drives, _ = dq.drives_from_espn_summary(summary())
    kinds = {p["play_type"] for d in drives for p in d["plays"]}
    assert kinds <= CLOSED and {"pass", "run", "penalty"} <= kinds
    m = dq.map_espn_play_type
    assert m("Pass Reception") == m("Pass Incompletion") == m("Sack") == m("Interception") == "pass"
    assert m("Rush") == "run" and m("Punt") == "punt" and m("Field Goal Good") == "field_goal"
    assert m("Penalty") == "penalty" and m("Fumble Recovery (Own)") == "other" and m(None) == "other"
    for t in ("Timeout", "End Period", "Two-minute warning", "End of Game"):
        assert m(t) is None


def test_live_variant_current_drive_play_without_end():
    summ = summary()
    cur = copy.deepcopy(summ["drives"]["previous"][1])
    cur["id"] = "live1"
    cur["plays"] = cur["plays"][:3]  # Rush, Timeout, Rush
    for p in cur["plays"]:
        p.pop("end", None)
    cur.pop("end", None)
    summ["drives"]["current"] = cur
    drives, source_plays = dq.drives_from_espn_summary(summ)
    assert len(drives) == 3 and drives[2]["drive_id"] == "live1" and source_plays == 19
    assert len(drives[2]["plays"]) == 2


def test_malformed_payloads_yield_none_not_errors():
    assert dq.drives_from_espn_summary({}) == ([], 0)
    assert dq.drives_from_espn_summary({"drives": {"previous": "x", "current": []}}) == ([], 0)
    bad = {"drives": {"previous": [None, {"plays": [None, {"type": "x", "start": []}], "offensivePlays": "7"}]}}
    drives, _ = dq.drives_from_espn_summary(bad)
    assert len(drives) == 1 and drives[0]["plays_n"] == 7 and drives[0]["start_yardline_100"] is None
    assert drives[0]["yards"] is None and drives[0]["plays"][0]["yards"] is None


def play(pid, **kw):
    base = dict(play_id=pid, fixed_drive=1, fixed_drive_result="Touchdown", posteam="DAL", qtr=1, down=1,
                ydstogo=10, yardline_100=75.0, yards_gained=5.0, play_type="pass", interception=0,
                fumble_lost=0, touchdown=0)
    base.update(kw)
    return NS(**base)


def test_stored_grouping_nulls_and_unassigned():
    rows = [play(3, yards_gained=None, play_type=None, yardline_100=None),
            play(1, yardline_100=70.0, play_type="pass"),
            play(2, play_type="no_play", yards_gained=-10.0),
            play(9, fixed_drive=None, play_type="kickoff"),
            play(10, fixed_drive=2, fixed_drive_result=None, play_type="odd", yards_gained=None, posteam="PHI")]
    drives, unassigned = dq.drives_from_plays(rows)
    assert unassigned == 1 and [d["drive_id"] for d in drives] == ["1", "2"]
    d1, d2 = drives
    assert [p["seq"] for p in d1["plays"]] == [1, 2, 3]  # play order
    assert d1["start_yardline_100"] == 70.0 and d1["yards"] == -5.0 and d1["result"] == "Touchdown"
    assert d1["is_score"] is True and d1["plays"][1]["is_penalty"] is True
    assert d1["plays"][2]["play_type"] == "other" and d1["plays"][2]["yards"] is None
    assert d2["result"] is None and d2["yards"] is None and d2["plays"][0]["play_type"] == "other"
    assert {p["play_type"] for d in drives for p in d["plays"]} <= CLOSED


# ---- review fixes: WR-05 (untrusted ESPN values), IN-01 (stored scoring_play) ----------------------

import logging  # noqa: E402

import pytest  # noqa: E402


@pytest.mark.parametrize("bad", ["nan", "inf", "-inf", "1e999", float("nan"), float("inf"), float("-inf"),
                                 "garbage", [], {}, True])
def test_non_finite_and_garbage_numbers_become_none(bad, caplog):
    assert dq._int(bad) is None and dq._num(bad) is None


def test_bad_values_null_the_field_not_the_chart(caplog):
    summ = summary()
    play0 = summ["drives"]["previous"][0]["plays"][0]
    play0["statYardage"] = "nan"
    play0["start"]["distance"] = float("inf")
    summ["drives"]["previous"][0]["yards"] = "inf"
    summ["drives"]["previous"][0]["offensivePlays"] = "-inf"
    with caplog.at_level(logging.WARNING, logger=dq.logger.name):
        drives, source_plays = dq.drives_from_espn_summary(summ)
    assert len(drives) == 2 and source_plays == 16
    assert drives[0]["yards"] is None and drives[0]["plays"][0]["yards"] is None
    assert drives[0]["plays"][0]["distance"] is None
    assert drives[0]["plays_n"] == len(drives[0]["plays"])  # offensivePlays was garbage, falls back
    assert any("non-finite" in r.getMessage() for r in caplog.records)
    assert "nan" not in " ".join(r.getMessage() for r in caplog.records)  # the value is never logged


def test_a_play_that_raises_is_skipped_and_logged(monkeypatch, caplog):
    summ = summary()
    real = dq._espn_play
    n = {"i": 0}

    def flaky(play):
        n["i"] += 1
        if n["i"] == 2:
            raise RuntimeError("boom")
        return real(play)

    monkeypatch.setattr(dq, "_espn_play", flaky)
    with caplog.at_level(logging.WARNING, logger=dq.logger.name):
        drives, _ = dq.drives_from_espn_summary(summ)
    assert len(drives) == 2 and sum(len(d["plays"]) for d in drives) == 11  # 12 minus the skipped one
    assert any("skipping an unparseable ESPN play" in r.getMessage() for r in caplog.records)


def test_non_string_team_abbreviations_are_dropped():
    summ = summary()
    summ["drives"]["previous"][0]["team"]["abbreviation"] = 123
    summ["drives"]["previous"][1]["team"]["abbreviation"] = {"x": 1}
    drives, _ = dq.drives_from_espn_summary(summ)
    assert [d["team"] for d in drives] == [None, None]
    summ["header"] = {"competitions": [{"competitors": [
        {"homeAway": "home", "team": {"abbreviation": 7}}, {"homeAway": "away", "team": {"abbreviation": "DAL"}}]}]}
    assert dq._espn_teams(summ) == {"home": None, "away": "DAL"}


def test_stored_scoring_play_follows_is_score():
    td = [play(1), play(2, touchdown=1), play(3)]
    d = dq.drives_from_plays(td)[0][0]
    assert [p["scoring_play"] for p in d["plays"]] == [False, True, False]  # explicit touchdown flag wins
    fg = [play(1), play(2, play_type="field_goal")]
    d = dq.drives_from_plays([NS(**{**vars(p), "fixed_drive_result": "Field goal"}) for p in fg])[0][0]
    assert d["is_score"] is True and [p["scoring_play"] for p in d["plays"]] == [False, True]
    punt = dq.drives_from_plays([play(1, fixed_drive_result="Punt")])[0][0]
    assert punt["is_score"] is False and punt["plays"][0]["scoring_play"] is False


# ---- plan 25-02: end_yardline_100 and start_clock ----------------------------------------------------

def _one(rows):
    return dq.drives_from_plays(rows)[0][0]


def test_stored_end_yardline_rules():
    d = _one([play(1, fixed_drive_result="Punt", yardline_100=40.0, yards_gained=12.0)])
    assert d["end_yardline_100"] == 28.0
    td = _one([play(1, yardline_100=40.0, yards_gained=12.0), play(2, yardline_100=28.0, yards_gained=28.0, touchdown=1)])
    assert td["end_yardline_100"] == 0.0
    td_short = _one([play(1, yardline_100=5.0, yards_gained=2.0, fixed_drive_result="Touchdown")])
    assert td_short["end_yardline_100"] == 0.0
    nogain = _one([play(1, fixed_drive_result="Punt", yardline_100=60.0, yards_gained=None)])
    assert nogain["end_yardline_100"] == 60.0
    assert _one([play(1, fixed_drive_result="Punt", yardline_100=5.0, yards_gained=20.0)])["end_yardline_100"] == 0.0
    assert _one([play(1, fixed_drive_result="Punt", yardline_100=95.0, yards_gained=-20.0)])["end_yardline_100"] == 100.0
    assert _one([play(1, fixed_drive_result="Punt", yardline_100=None)])["end_yardline_100"] is None


def test_stored_start_clock():
    q = dq._quarter_clock
    assert q(3, 1380) == "8:00" and q(4, 900) == "15:00" and q(1, 3600) == "15:00" and q(2, 1800 + 59) == "0:59"
    assert q(5, 300) is None and q(1, None) is None and q(None, 100) is None and q(4, 1000) is None
    d = _one([play(1, qtr=3, game_seconds_remaining=1380)])
    assert d["start_clock"] == "8:00"
    assert _one([play(1)])["start_clock"] is None  # no game_seconds_remaining attribute


def test_espn_end_and_clock_on_final_fixture():
    summ = summary()
    drives, _ = dq.drives_from_espn_summary(summ)
    for raw, d in zip(summ["drives"]["previous"], drives):
        assert d["end_yardline_100"] == d["plays"][-1]["end_yardline_100"]
        assert d["start_clock"] == d["plays"][0]["start_clock"] == raw["start"]["clock"]["displayValue"]
    assert drives[0]["start_clock"] == "3:42" and drives[1]["start_clock"] == "1:16"
    # drive-level end has no yardsToEndzone: the value comes from the last play, not the drive end
    assert drives[0]["end_yardline_100"] == 88 and drives[1]["end_yardline_100"] == 70


def test_espn_drive_without_plays_has_none():
    summ = summary()
    del summ["drives"]["previous"][0]["start"]
    summ["drives"]["previous"][0]["plays"] = []
    drives, _ = dq.drives_from_espn_summary(summ)
    assert drives[0]["end_yardline_100"] is None and drives[0]["start_clock"] is None


def test_espn_defensive_end_and_clock():
    summ = summary()
    plays = summ["drives"]["previous"][0]["plays"]
    for p in plays:
        p["end"] = "oops"
        p["clock"] = 222
        p.get("start", {}).pop("clock", None)
    summ["drives"]["previous"][0]["start"] = "bad"
    drives, _ = dq.drives_from_espn_summary(summ)
    assert drives[0]["end_yardline_100"] is None and drives[0]["start_clock"] is None
    assert len(drives) == 2


def test_opp_touchdown_is_not_a_score():
    assert "opp touchdown" not in dq.SCORING_RESULTS
    d = _one([play(1, fixed_drive_result="Opp touchdown", yardline_100=30.0, yards_gained=0.0, interception=1)])
    assert d["result"] == "Opp touchdown" and d["is_score"] is False and d["end_yardline_100"] == 30.0


def test_stored_team_codes_are_normalised_to_espn_display_codes():
    assert _one([play(1, posteam="LA")])["team"] == "LAR"
    assert _one([play(1, posteam="WAS")])["team"] == "WSH"
    assert _one([play(1, posteam="DAL")])["team"] == "DAL"
    assert _one([play(1, posteam=None)])["team"] is None


def test_defensive_touchdown_is_not_a_scoring_play():
    d = _one([play(1, interception=1), play(2, fixed_drive_result="Opp touchdown", interception=1, touchdown=1)])
    assert d["is_score"] is False and not any(p["scoring_play"] for p in d["plays"])


def test_espn_yard_lines_are_clamped_to_the_field():
    summ = summary()
    p = summ["drives"]["previous"][0]["plays"][0]
    p["start"]["yardsToEndzone"] = 140
    p["end"] = {"yardsToEndzone": -7}
    play0 = dq.drives_from_espn_summary(summ)[0][0]["plays"][0]
    assert play0["start_yardline_100"] == 100 and play0["end_yardline_100"] == 0
