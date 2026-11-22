"""D-02 faithfulness: published nflverse weekly values reproduce exactly from the stored plays."""
from collections import defaultdict
from pathlib import Path

from src.nflverse import columns as C
from src.nflverse import parse

FIX = Path(__file__).parent / "fixtures" / "nflverse"
TOL = 1e-6


def _plays():
    return list(parse.parse_pbp(parse.stream_rows(FIX / "pbp_2025_excerpt.csv.gz", C.PBP_COLUMNS)))


def _stats():
    rows = parse.parse_stats(
        parse.stream_rows(FIX / "stats_player_week_2025_excerpt.csv", parse.stats_wanted("week")), "REG", "week")
    return {(r["week"], r["gsis_id"]): r for r in rows}


def _group(plays, id_col, types, value):
    out = defaultdict(list)
    for p in plays:
        if p["play_type"] in types and p[id_col] and p[value] is not None:
            out[(p["week"], p[id_col])].append(p[value])
    return out


def _compare(published_col, grouped, reduce_fn, stats, require=None):
    comparisons = 0
    for key, vals in grouped.items():
        pub = stats.get(key)
        if pub is None or pub[published_col] is None:
            continue
        assert abs(pub[published_col] - reduce_fn(vals)) < TOL, (key, published_col)
        comparisons += 1
    return comparisons


def test_passing_epa_reproduces_from_qb_epa():
    g = _group(_plays(), "passer_player_id", ("pass", "qb_spike"), "qb_epa")
    comparisons = _compare("passing_epa", g, sum, _stats())
    assert comparisons >= 3


def test_passing_cpoe_is_mean_in_percentage_points():
    g = _group(_plays(), "passer_player_id", ("pass", "qb_spike"), "cpoe")
    stats = _stats()
    comparisons = _compare("passing_cpoe", g, lambda v: sum(v) / len(v), stats)
    assert comparisons >= 2
    assert any(abs(r["passing_cpoe"]) > 1 for r in stats.values() if r["passing_cpoe"] is not None)


def test_rushing_epa_reproduces():
    g = _group(_plays(), "rusher_player_id", ("run", "qb_kneel"), "epa")
    comparisons = _compare("rushing_epa", g, sum, _stats())
    assert comparisons >= 5


def test_receiving_epa_reproduces():
    g = _group(_plays(), "receiver_player_id", ("pass", "run", "qb_spike", "qb_kneel"), "epa")
    comparisons = _compare("receiving_epa", g, sum, _stats())
    assert comparisons >= 5


def test_total_comparisons_never_vacuous_and_targets_documented():
    plays, stats = _plays(), _stats()
    total = 0
    for col, idc, types, val, fn in (
        ("passing_epa", "passer_player_id", ("pass", "qb_spike"), "qb_epa", sum),
        ("rushing_epa", "rusher_player_id", ("run", "qb_kneel"), "epa", sum),
        ("receiving_epa", "receiver_player_id", ("pass", "run", "qb_spike", "qb_kneel"), "epa", sum),
    ):
        total += _compare(col, _group(plays, idc, types, val), fn, stats)
    assert total >= 10, f"only {total} comparisons"
    # Published targets are NOT asserted exact: pbp receiver rows can differ (pitfall 6).
    counts = defaultdict(int)
    for p in plays:
        if p["receiver_player_id"] and p["play_type"] == "pass":
            counts[(p["week"], p["receiver_player_id"])] += 1
    diffs = [(k, counts[k], stats[k]["targets"]) for k in counts if k in stats and stats[k]["targets"] is not None]
    assert diffs, "no targets comparable"
