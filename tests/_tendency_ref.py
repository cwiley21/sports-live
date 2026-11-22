"""Independent csv-only recompute of the Phase 12.1 P-scan team counters (no src imports)."""
import csv
import gzip
from collections import defaultdict
from pathlib import Path

FIX = Path(__file__).parent / "fixtures" / "nflverse"
MISSING = ("", "NA")


def raw(name):
    opener = gzip.open if name.endswith(".gz") else open
    with opener(FIX / name, "rt", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def fl(v):
    return None if v in MISSING else float(v)


def it(v):
    if v in MISSING:
        return None
    if v.upper() in ("TRUE", "FALSE"):
        return 1 if v.upper() == "TRUE" else 0
    return int(float(v))


def _pid(v):
    return str(int(float(v)))


def _expected():
    """{(game_id, team, side): {counter: value}} from raw strings only."""
    ftn = {(r["nflverse_game_id"], _pid(r["nflverse_play_id"])): r
           for r in raw("ftn_charting_2025_excerpt.csv")}
    games = {r["game_id"] for r in raw("games_excerpt.csv") if r["home_score"] not in MISSING}
    out = defaultdict(lambda: defaultdict(float))
    for r in raw("pbp_2025_excerpt.csv.gz"):
        if r["game_id"] not in games or r["play_type"] not in ("pass", "run"):
            continue
        if (it(r["two_point_attempt"]) or 0) or r["posteam"] in MISSING:
            continue
        f = ftn.get((r["game_id"], _pid(r["play_id"])))

        def g(c):
            return it(f[c]) if f else None

        sack, pa = it(r["sack"]) or 0, it(r["pass_attempt"]) == 1
        dbk = it(r["qb_dropback"]) == 1
        down, yg = it(r["down"]), fl(r["yards_gained"])
        wp, hs, qtr = fl(r["wp"]), fl(r["half_seconds_remaining"]), it(r["qtr"])
        neu = (down in (1, 2) and wp is not None and 0.2 <= wp <= 0.8 and hs is not None
               and hs > 120 and qtr is not None and qtr <= 4)
        air = fl(r["air_yards"])
        airp = pa and not sack and air is not None
        c3, f3 = it(r["third_down_converted"]) == 1, it(r["third_down_failed"]) == 1
        d = {
            "pass_att": pa and not sack, "rush_att": it(r["rush_attempt"]) == 1,
            "sacks": sack == 1, "sack_d": (pa and not sack) or sack == 1,
            "scrambles": it(r["qb_scramble"]) == 1, "early_n": down in (1, 2),
            "early_db": down in (1, 2) and dbk, "neu_n": neu, "neu_db": neu and dbk,
            "n_pass_oe": fl(r["pass_oe"]) is not None,
            "expl": (r["play_type"] == "pass" and yg is not None and yg >= 20)
            or (r["play_type"] == "run" and yg is not None and yg >= 10),
            "turnovers": it(r["interception"]) == 1 or it(r["fumble_lost"]) == 1,
            "shotgun_n": it(r["shotgun"]) == 1, "nohuddle_n": it(r["no_huddle"]) == 1,
            "air_n": airp, "deep_n": airp and air >= 20,
            "t3_conv": c3, "t3_att": c3 or f3,
            "pa_n": dbk and g("is_play_action") == 1,
            "pa_d": dbk and g("is_play_action") is not None,
            "scr_n": dbk and g("is_screen_pass") == 1,
            "scr_d": dbk and g("is_screen_pass") is not None,
            "rpo_n": g("is_rpo") == 1, "rpo_d": g("is_rpo") is not None,
            "rush_n": dbk and g("n_pass_rushers") is not None,
        }
        sums = {
            "sum_pass_oe": fl(r["pass_oe"]) or 0.0, "yards": yg or 0.0,
            "air_sum": air if airp else 0.0,
            "rush_sum": g("n_pass_rushers") if dbk and g("n_pass_rushers") is not None else 0.0,
        }
        for side, team in (("off", r["posteam"]), ("def", r["defteam"])):
            row = out[(r["game_id"], team, side)]
            for k, v in d.items():
                row[k] += 1 if v else 0
            for k, v in sums.items():
                row[k] += v
    return out
