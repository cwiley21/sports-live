import pytest

from src.analytics.nfl import windows as W


def ids(c):
    return [x["id"] for x in W.window_labels(c)]


def test_labels_by_count():
    lab = {x["id"]: x for x in W.window_labels(12)}
    assert lab["l5"]["text"] == "L5" and lab["l5"]["accessible"] == "Last 5 games"
    assert lab["l10"]["text"] == "L10" and lab["season"]["text"] == "Season"
    lab = {x["id"]: x for x in W.window_labels(7)}
    assert lab["l5"]["text"] == "L5" and lab["l10"]["text"] == "Last 7 games"
    lab = {x["id"]: x for x in W.window_labels(3)}
    assert lab["l5"]["text"] == "Last 3 games" and "l10" not in lab
    assert W.window_labels(2)[0]["text"] == "Last 2 games"
    one = W.window_labels(1)
    assert one[0]["text"] == "Last game" and ids(1) == ["l5", "season"]
    assert W.window_labels(0) == []
    assert ids(5) == ["l5", "season"]


def test_selected_flag():
    sel = [x["id"] for x in W.window_labels(12, requested="l10") if x["selected"]]
    assert sel == ["l10"]


def test_window_games():
    for c in (0, 3, 7, 12):
        assert W.window_games("l5", c) == min(5, c)
        assert W.window_games("l10", c) == min(10, c)
        assert W.window_games("season", c) == c
    with pytest.raises(ValueError):
        W.window_games("l3", 4)


def test_mid_rank():
    assert W.mid_rank_percentile(1, [1]) == 50
    assert [W.mid_rank_percentile(v, [1, 2]) for v in (1, 2)] == [25, 75]
    vals = [1, 2, 3, 4, 5]
    assert [W.mid_rank_percentile(v, vals) for v in vals] == [10, 30, 50, 70, 90]
    assert W.mid_rank_percentile(2, [1, 2, 2, 3]) == 50  # (1 + 1)/4
    assert W.mid_rank_percentile(1, vals, higher_better=False) == 90
    assert W.mid_rank_percentile(5, vals, higher_better=False) == 10


def test_floor_and_percentile_for():
    assert W.below_floor(99, 100) and not W.below_floor(100, 100)
    r = W.percentile_for(3, [1, 2, 3], n=10, floor=100)
    assert r["percentile"] is None and r["cohort_size"] == 3
    r = W.percentile_for(3, [1, 2, 3], n=100, floor=100)
    assert r["percentile"] == 83 and r["has_peers"]
    assert not W.percentile_for(3, [3], n=100, floor=100)["has_peers"]


def test_standardise():
    assert W.standardise(100, 0, 1) == 2.5 and W.standardise(-100, 0, 1) == -2.5
    assert W.standardise(5, 3, 0) == 0
    assert W.standardise(2, 0, 1) == 2


def test_edge_verdict():
    assert W.EDGE_SD == 0.25
    assert W.edge_verdict(0.24, 0)["verdict"] == "even"
    v = W.edge_verdict(0.25, 0)
    assert v["verdict"] == "edge" and v["side"] == "offense"
    assert W.edge_verdict(0, 0.5)["side"] == "defense"


def test_season_type():
    assert W.normalise_season_type("reg") == "REG"
    assert W.normalise_season_type("Both") == "BOTH"
    for bad in ("x", "", None):
        with pytest.raises(ValueError):
            W.normalise_season_type(bad)
