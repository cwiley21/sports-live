"""Pure SGP logic: payout tables, entry settlement, leg evaluation, market->stat map.

No DB access, no FastAPI imports. All multipliers are TOTAL-return (stake included).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Sequence

MIN_LEGS = 2
MAX_LEGS = 6
FLEX_MIN_LEGS = 3

# n_legs -> total-return multiplier when all legs hit
POWER: dict[int, float] = {2: 3, 3: 5, 4: 10, 5: 20, 6: 40}
# n_legs -> {hits: total-return multiplier}; unlisted = 0x
FLEX: dict[int, dict[int, float]] = {
    3: {3: 2.25, 2: 1.25},
    4: {4: 5, 3: 1.5},
    5: {5: 10, 4: 2, 3: 0.4},
    6: {6: 25, 5: 2, 4: 0.4},
}


def valid_leg_count(play_type: str, n: int) -> bool:
    if play_type == "power":
        return MIN_LEGS <= n <= MAX_LEGS
    if play_type == "flex":
        return FLEX_MIN_LEGS <= n <= MAX_LEGS
    return False


def payout_total(play_type: str, n_legs: int, hits: int) -> float:
    if play_type == "power":
        return float(POWER.get(n_legs, 0)) if hits == n_legs else 0.0
    if play_type == "flex":
        return float(FLEX.get(n_legs, {}).get(hits, 0))
    return 0.0


def all_hit_profit_multiplier(play_type: str, n_legs: int) -> float:
    return payout_total(play_type, n_legs, n_legs) - 1


@dataclass(frozen=True)
class SettleResult:
    status: str  # win | loss | refund
    total_multiplier: float
    hits: int
    misses: int
    voids: int
    effective_legs: int
    note: str | None = None

    def profit(self, wager: int | float) -> int:
        if self.status == "refund":
            return 0
        return round(wager * (self.total_multiplier - 1))


def settle_entry(play_type: str, leg_results: Sequence[str]) -> SettleResult:
    if play_type not in ("power", "flex"):
        raise ValueError(f"unknown play_type: {play_type}")
    for r in leg_results:
        if r not in ("hit", "miss", "void"):
            raise ValueError(f"unsettled leg result: {r}")
    hits = sum(r == "hit" for r in leg_results)
    misses = sum(r == "miss" for r in leg_results)
    voids = sum(r == "void" for r in leg_results)
    eff = hits + misses

    min_eff = MIN_LEGS if play_type == "power" else FLEX_MIN_LEGS
    if eff < min_eff:
        note = None
        if voids:
            note = (
                "Voided leg dropped Flex below 3 legs - refunded"
                if play_type == "flex"
                else "Voided legs dropped Power below 2 legs - refunded"
            )
        return SettleResult("refund", 1.0, hits, misses, voids, eff, note)

    total = payout_total(play_type, eff, hits)
    note = f"Priced as {eff}-leg {play_type.capitalize()}" if voids else None
    status = "win" if total >= 1 else "loss"
    return SettleResult(status, total, hits, misses, voids, eff, note)


def evaluate_leg(pick: str, line: float, actual: float | None) -> str:
    if pick not in ("more", "less"):
        raise ValueError(f"invalid pick: {pick}")
    if actual is None or actual == line:
        return "void"
    if pick == "more":
        return "hit" if actual > line else "miss"
    return "hit" if actual < line else "miss"


# sport -> market key -> columns on PlayerGameStat (value = sum of columns)
STAT_COLUMNS: dict[str, dict[str, tuple[str, ...]]] = {
    "nba": {
        "player_points": ("pts",),
        "player_rebounds": ("reb",),
        "player_assists": ("ast",),
        "player_threes": ("fg3m",),
        "player_blocks": ("blk",),
        "player_steals": ("stl",),
        "player_turnovers": ("tov",),
        "player_field_goals": ("fgm",),
        "player_frees_made": ("ftm",),
        "player_frees_attempts": ("fta",),
        "player_points_rebounds_assists": ("pts", "reb", "ast"),
        "player_points_rebounds": ("pts", "reb"),
        "player_points_assists": ("pts", "ast"),
        "player_rebounds_assists": ("reb", "ast"),
        "player_blocks_steals": ("blk", "stl"),
    },
    "nfl": {
        "player_pass_yds": ("pass_yds",),
        "player_pass_tds": ("pass_td",),
        "player_pass_attempts": ("pass_att",),
        "player_pass_completions": ("pass_cmp",),
        "player_pass_interceptions": ("pass_int",),
        "player_rush_yds": ("rush_yds",),
        "player_rush_attempts": ("rush_att",),
        "player_rush_tds": ("rush_td",),
        "player_rush_longest": ("rush_long",),
        "player_receptions": ("rec",),
        "player_reception_yds": ("rec_yds",),
        "player_reception_tds": ("rec_td",),
        "player_reception_longest": ("rec_long",),
        "player_pass_rush_yds": ("pass_yds", "rush_yds"),
        "player_rush_reception_yds": ("rush_yds", "rec_yds"),
        "player_pass_rush_reception_yds": ("pass_yds", "rush_yds", "rec_yds"),
        "player_rush_reception_tds": ("rush_td", "rec_td"),
        "player_pass_rush_reception_tds": ("pass_td", "rush_td", "rec_td"),
        "player_sacks": ("def_sacks",),
        "player_solo_tackles": ("def_solo",),
        "player_defensive_interceptions": ("def_int",),
        "player_field_goals": ("kick_fgm",),
        "player_kicking_points": ("kick_pts",),
        "player_pats": ("kick_xpm",),
    },
    "mlb": {
        "batter_hits": ("bat_h",),
        "batter_home_runs": ("bat_hr",),
        "batter_rbis": ("bat_rbi",),
        "batter_walks": ("bat_bb",),
        "batter_strikeouts": ("bat_so",),
        "batter_runs_scored": ("bat_r",),
        "pitcher_strikeouts": ("pit_k",),
        "pitcher_outs": ("pit_outs",),
        "pitcher_hits_allowed": ("pit_h",),
        "pitcher_walks": ("pit_bb",),
        "pitcher_earned_runs": ("pit_er",),
    },
}

UNSUPPORTED_MARKETS: dict[str, frozenset[str]] = {
    "nba": frozenset({
        "player_points_q1", "player_rebounds_q1", "player_assists_q1",
        "player_first_basket", "player_first_team_basket", "player_method_of_first_basket",
        "player_double_double", "player_triple_double",
    }),
    "nfl": frozenset({
        "player_1st_td", "player_last_td", "player_tds_over",
        "player_pass_longest_completion", "player_anytime_td", "player_tackles_assists",
    }),
    "mlb": frozenset({"batter_doubles", "batter_total_bases"}),
}


def is_supported_market(sport: str, market: str) -> bool:
    return market in STAT_COLUMNS.get(sport, {})


def stat_value(sport: str, market: str, getter: Callable[[str], Any]) -> float | None:
    cols = STAT_COLUMNS.get(sport, {}).get(market)
    if not cols:
        return None
    total = 0.0
    for c in cols:
        v = getter(c)
        if v is None:
            return None
        total += v
    return total


def tier_preview(play_type: str, n_legs: int, wager: int | float) -> list[dict]:
    if play_type == "power":
        tiers = {n_legs: POWER[n_legs]} if n_legs in POWER else {}
    else:
        tiers = FLEX.get(n_legs, {})
    out = []
    for hits in sorted(tiers, reverse=True):
        total = tiers[hits]
        out.append({
            "hits": hits,
            "total": round(wager * total),
            "profit": round(wager * (total - 1)),
        })
    return out


def payout_tables_json() -> dict:
    return {
        "power": {str(k): v for k, v in POWER.items()},
        "flex": {str(n): {str(h): m for h, m in t.items()} for n, t in FLEX.items()},
    }
