import re
from pathlib import Path

import pytest

from src.analytics.nfl import takeaways as T


def test_t1_bands():
    assert T.t1(92, "WR", "target share") == "Top 8% of WRs in target share."
    assert T.t1(72, "WR", "target share") == (
        "Above the WR average in target share (72nd percentile).")
    assert T.t1(50, "WR", "target share") == "Near the WR average in target share."
    assert T.t1(25, "WR", "target share") == (
        "Below the WR average in target share (25th percentile).")
    assert T.t1(7, "WR", "target share") == "Bottom 7% of WRs in target share."
    assert T.t1(100, "WR", "x").startswith("Top 1%")
    assert T.t1(0, "WR", "x").startswith("Bottom 1%")
    assert T.t1(90, "WR", "x").startswith("Top 10%")
    assert T.t1(10, "WR", "x").startswith("Bottom 10%")


def test_t1_descriptive():
    assert T.t1(70, "QB", "aDOT", descriptive=True, value_text="aDOT 8.4 yd") == (
        "Throws deeper than 70% of QBs (aDOT 8.4 yd).")
    assert T.t1(30, "QB", "aDOT", descriptive=True, value_text="aDOT 6.1 yd") == (
        "Shorter than 70% of QBs (aDOT 6.1 yd).")


def test_t1_window():
    assert T.t1(92, "WR", "target share", window_k=3) == (
        "Top 8% of WRs in target share over the last 3 games.")
    assert T.t1(92, "WR", "target share", window_k=1).endswith("over the last game.")


def test_t3():
    assert T.t3(3, 0.18, 0.05, "EPA/dropback") == (
        "Last 3 games: +0.18 EPA/dropback, up from +0.05 for the season.")
    assert "down from" in T.t3(5, -0.10, 0.05, "EPA/dropback")
    assert T.t3(4, 0.06, 0.05, "EPA/dropback").endswith("in line with the season.")
    assert T.t3(1, 0.30, 0.05, "EPA/dropback").startswith("Last game: ")


def test_t4():
    assert T.t4("Bills", "offense", 8, 0.06, True) == (
        "Bills offense is 8th of 32 in EPA/play, +0.06 better than league average.")
    s = T.t4("Bills", "offense", 20, -0.06, False, window_k=3)
    assert s == ("Bills offense is 20th of 32 in EPA/play, 0.06 worse than league average "
                 "over the last 3 games.")


def test_t5():
    assert T.t5("Bills", "strong offense, weak defense", 8, 24) == (
        "Bills sit in the strong offense, weak defense corner: 8th on offense, "
        "24th on defense.")


def test_t6():
    assert T.t6("offense", "Bills", "+0.12 EPA/play", 8, "Dolphins", 21) == (
        "Bills' offense (+0.12 EPA/play, 8th of 32) faces the Dolphins' defense, "
        "21st of 32 in EPA allowed.")
    swapped = T.t6("defense", "Bills", "-0.05 EPA/play allowed", 5, "Dolphins", 20)
    assert "Dolphins' offense" in swapped
    with pytest.raises(ValueError):
        T.t6("x", "a", "b", 1, "c", 2)


def test_ordinals_and_banned_words():
    got = {n: T.ordinal(n) for n in (1, 2, 3, 4, 11, 12, 13, 21, 22, 23, 101, 111)}
    assert got[11] == "11th" and got[12] == "12th" and got[13] == "13th"
    assert got[21] == "21st" and got[22] == "22nd" and got[23] == "23rd"
    assert got[101] == "101st" and got[111] == "111th"
    banned = re.compile(r"expected|projected|should", re.I)
    outputs = [T.t1(p, "WR", "m", window_k=k) for p in (3, 20, 50, 70, 95) for k in (None, 1, 3)]
    outputs += [T.t3(3, 0.1, 0.0, "u"), T.t4("A", "offense", 1, 0.1, True),
                T.t5("A", "q", 1, 2), T.t6("offense", "A", "v", 1, "B", 2)]
    assert not any(banned.search(s) for s in outputs)


def test_pick_takeaway_metric():
    rows = [
        {"key": "a", "direction": "higher_better", "percentile": 60, "z": 0.3},
        {"key": "b", "direction": "higher_better", "percentile": 10, "z": -1.9},
        {"key": "c", "direction": "descriptive", "percentile": 99, "z": 2.4},
        {"key": "d", "direction": "lower_better", "percentile": None, "z": None},
    ]
    assert T.pick_takeaway_metric(rows)["key"] == "b"
    assert T.pick_takeaway_metric(rows, by="z")["key"] == "b"
    only_desc = [rows[2]]
    assert T.pick_takeaway_metric(only_desc)["key"] == "c"
    assert T.pick_takeaway_metric([rows[3]]) is None
    tie = [{"key": "x", "direction": "higher_better", "percentile": 70},
           {"key": "y", "direction": "higher_better", "percentile": 30}]
    assert T.pick_takeaway_metric(tie)["key"] == "x"


def test_source_has_no_banned_words():
    src = Path(T.__file__).read_text(encoding="utf-8")
    code = [ln for ln in src.splitlines() if not ln.lstrip().startswith("#")]
    assert not re.search(r"expected|projected|should", "\n".join(code), re.I)


def test_descriptive_takeaway_wording_fits_the_metric():
    """ME-04: a QB whose only percentile is time to throw must not 'throw deeper'."""
    from src.analytics.nfl.player_queries import _t1_text

    ttt = {"key": "ngs_time_to_throw", "direction": "descriptive", "percentile": 72, "value": 2.94,
           "unit": "s", "format": "sec", "label": "Time to throw"}
    s = _t1_text(ttt, "QB", None)
    assert s == "Holds the ball longer than 72% of QBs (2.9 s)." and "deeper" not in s
    assert _t1_text({**ttt, "percentile": 20}, "QB", None).startswith("Gets the ball out faster than 80%")
    adot = {**ttt, "key": "adot", "value": 8.4, "unit": "yd", "format": "yd", "label": "aDOT"}
    assert _t1_text(adot, "QB", None) == "Throws deeper than 72% of QBs (8.4 yd)."
    ays = {**ttt, "key": "air_yards_share", "value": 0.31, "unit": "%", "format": "rate"}
    assert "air yards" in _t1_text(ays, "REC", None) and "(31.0%)" in _t1_text(ays, "REC", None)
    assert _t1_text({**ttt, "key": "team_def_blitz_rate"}, "QB", None) is None
