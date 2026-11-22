"""Pure parlay logic: pricing, validation, leg outcome, settlement, cover hint.

No database, network, FastAPI or clock access. Unlike straight picks (where a
push counts as a loss, see ``resolution.determine_outcome``), a push on a
parlay leg DROPS the leg and the parlay reprices over the remaining legs.

Pricing: combined decimal = product(leg decimals) * (1 - SAME_GAME_HAIRCUT)^E,
where E = sum over games of max(0, legs_in_game - 1). The haircut is applied
to total decimal odds (not to profit).
"""
from collections import Counter
from typing import Optional

SAME_GAME_HAIRCUT = 0.20
MIN_LEGS = 2
MAX_LEGS = 10
MARKETS = ("moneyline", "spread", "over_under")


class ParlayError(ValueError):
    """Invalid parlay input (user-readable message)."""


def american_to_decimal(odds: float) -> float:
    if odds == 0:
        raise ParlayError("Invalid American odds: 0")
    if odds > 0:
        return 1 + odds / 100
    return 1 + 100 / abs(odds)


def decimal_to_american(d: float) -> int:
    """Display only; payouts are always computed from the stored decimal."""
    if d >= 2:
        return int(round((d - 1) * 100))
    return int(round(-100 / (d - 1)))


def combined_decimal(legs: list[tuple[str, float]]) -> float:
    """legs: (game_key, decimal) for EFFECTIVE legs; game_key = f"{sport}:{game_id}"."""
    if not legs:
        raise ParlayError("No legs to price")
    base = 1.0
    for _, dec in legs:
        base *= dec
    counts = Counter(k for k, _ in legs)
    extra = sum(max(0, n - 1) for n in counts.values())
    return round(base * (1 - SAME_GAME_HAIRCUT) ** extra, 6)


def profit_for(stake: float, decimal: float) -> int:
    return int(round(stake * (decimal - 1)))


# --- placement helpers ---

def _eq(a: Optional[str], b: Optional[str]) -> bool:
    return (a or "").upper() == (b or "").upper()


def leg_home_line(market, pick, home_abbr, away_abbr, shown_line) -> Optional[float]:
    """Convert the line as shown for the picked side to the HOME perspective."""
    if market == "moneyline":
        if not (_eq(pick, home_abbr) or _eq(pick, away_abbr)):
            raise ParlayError("Pick must be one of the teams")
        return None
    if market == "spread":
        if _eq(pick, home_abbr):
            return shown_line
        if _eq(pick, away_abbr):
            return None if shown_line is None else -shown_line
        raise ParlayError("Pick must be one of the teams")
    if market == "over_under":
        if (pick or "").upper() not in ("OVER", "UNDER"):
            raise ParlayError("Pick must be OVER or UNDER")
        return shown_line
    raise ParlayError(f"Unknown market: {market}")


def current_leg_price(odds: dict, home_abbr, away_abbr, market, pick):
    """Return (home_line, american_odds) from an odds dict; missing -> None."""
    if market == "moneyline":
        if _eq(pick, home_abbr):
            return None, odds.get("home_ml_odds")
        if _eq(pick, away_abbr):
            return None, odds.get("away_ml_odds")
        return None, None
    if market == "spread":
        price = odds.get("spread_odds")
        if _eq(pick, away_abbr) and odds.get("spread_away_odds") is not None:
            price = odds.get("spread_away_odds")
        return odds.get("spread"), price
    if market == "over_under":
        p = (pick or "").upper()
        if p == "OVER":
            return odds.get("total"), odds.get("over_odds")
        if p == "UNDER":
            return odds.get("total"), odds.get("under_odds")
    return None, None


def find_moved_legs(legs: list[dict]) -> list[dict]:
    moved = []
    for leg in legs:
        shown_home = leg_home_line(
            leg["market"], leg["pick"], leg["home_abbr"], leg["away_abbr"], leg["shown_line"]
        )
        cur_line = leg["cur_home_line"]
        line_moved = (shown_home is None) != (cur_line is None) or (
            shown_home is not None and abs(shown_home - cur_line) > 1e-6
        )
        odds_moved = leg["shown_odds"] != leg["cur_odds"]
        if not (line_moved or odds_moved):
            continue
        new_line = cur_line
        if (
            leg["market"] == "spread"
            and cur_line is not None
            and _eq(leg["pick"], leg["away_abbr"])
        ):
            new_line = -cur_line
        moved.append({
            "sport": leg["sport"],
            "game_id": leg["game_id"],
            "market": leg["market"],
            "pick": leg["pick"],
            "old_line": leg["shown_line"],
            "old_odds": leg["shown_odds"],
            "new_line": new_line,
            "new_odds": leg["cur_odds"],
        })
    return moved


def validate_legs(legs: list[dict]) -> None:
    if len(legs) < MIN_LEGS or len(legs) > MAX_LEGS:
        raise ParlayError("A parlay needs 2 to 10 legs")
    seen = set()
    for leg in legs:
        if leg.get("market") not in MARKETS:
            raise ParlayError(f"Unsupported market: {leg.get('market')}")
        if not (leg.get("pick") or "").strip():
            raise ParlayError("Every leg needs a pick")
        key = (leg["sport"], str(leg["game_id"]), leg["market"])
        if key in seen:
            raise ParlayError("Conflicting or duplicate legs for the same game market")
        seen.add(key)


# --- outcome / settlement ---

def leg_margin(market, pick, home_abbr, away_abbr, home_score, away_score, line) -> Optional[float]:
    """Margin > 0 win, < 0 loss, == 0 push; same sign conventions as determine_outcome.

    line: HOME-perspective spread, or game total for over_under, None for moneyline.
    """
    p = (pick or "").upper()
    if market == "moneyline":
        if _eq(p, home_abbr):
            return home_score - away_score
        if _eq(p, away_abbr):
            return away_score - home_score
        return None
    if market == "spread":
        if line is None:
            return None
        if _eq(p, home_abbr):
            return home_score - away_score + line
        if _eq(p, away_abbr):
            return away_score - home_score - line
        return None
    if market == "over_under":
        if line is None:
            return None
        combined = home_score + away_score
        if p == "OVER":
            return combined - line
        if p == "UNDER":
            return line - combined
        return None
    return None


def leg_result(market, pick, home_abbr, away_abbr, home_score, away_score, line) -> Optional[str]:
    """Tri-state "won" / "lost" / "push", or None (caller voids: line_missing).

    Does not reuse determine_outcome (it maps push to False). A tied NFL/NBA
    moneyline (margin 0) is a push. MLB tied ML is voided by the resolver via
    resolution.is_tied_moneyline before reaching here.
    """
    m = leg_margin(market, pick, home_abbr, away_abbr, home_score, away_score, line)
    if m is None:
        return None
    if m > 0:
        return "won"
    if m < 0:
        return "lost"
    return "push"


def is_busted(statuses: list[str]) -> bool:
    return any(s == "lost" for s in statuses)


def settle_parlay(legs: list[dict], stake: float) -> dict:
    """legs: dicts with game_key, decimal, status (pending|won|lost|push|void)."""
    if any(l["status"] == "pending" for l in legs):
        raise ParlayError("Cannot settle a parlay with pending legs")
    effective = [(l["game_key"], l["decimal"]) for l in legs if l["status"] == "won"]
    n_eff = len(effective)
    if is_busted([l["status"] for l in legs]):
        return {"is_correct": False, "points": -int(round(stake)), "decimal_final": None,
                "effective_legs": n_eff, "void_reason": None}
    if n_eff == 0:
        return {"is_correct": None, "points": 0, "decimal_final": 1.0,
                "effective_legs": 0, "void_reason": "all_legs_void_or_push"}
    dec = effective[0][1] if n_eff == 1 else combined_decimal(effective)
    return {"is_correct": True, "points": profit_for(stake, dec), "decimal_final": dec,
            "effective_legs": n_eff, "void_reason": None}


def cover_hint(market, pick, home_abbr, away_abbr, home_score, away_score, line) -> Optional[str]:
    """Display-only: covering / not_covering / push on the CURRENT score."""
    m = leg_margin(market, pick, home_abbr, away_abbr, home_score, away_score, line)
    if m is None:
        return None
    return "covering" if m > 0 else "not_covering" if m < 0 else "push"
