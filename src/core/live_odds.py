"""Pure live-odds core (Phase 10): parse one Odds API in-play event, price a pick from
its own side, and (below) gate freshness.

Pure: no DB, no network, no settings, no wall clock. `now` is always a parameter.
The Odds API is the only live source (D-01). Live markets are exactly moneyline, spread
and over_under (D-09). Nothing here knows about a sport (D-06).
"""
import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

SOURCE_ODDS_API = "the_odds_api"
MARKETS = ("moneyline", "spread", "over_under")

# RESEARCH A4 (UNCONFIRMED): books use +/-10000 style placeholders for "no price". Treat any
# price with abs >= this as unavailable rather than offer a bet on a sentinel.
PLACEHOLDER_ODDS_ABS = 10000

_ML_FIELDS = ("home_ml_odds", "away_ml_odds")
_SPREAD_FIELDS = ("spread", "spread_home_odds", "spread_away_odds")
_TOTAL_FIELDS = ("total", "over_odds", "under_odds")


def _valid_price(value: Any) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if float(value) != int(value):
        return None
    iv = int(value)
    if abs(iv) < 100 or abs(iv) >= PLACEHOLDER_ODDS_ABS:
        return None
    return iv


def _valid_line(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    f = float(value)
    return f if math.isfinite(f) else None


def _parse_ts(value: Any) -> Optional[datetime]:
    """ISO string -> naive UTC datetime; anything unparseable -> None."""
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _eq(a: Any, b: Any) -> bool:
    return a is not None and b is not None and str(a).strip().upper() == str(b).strip().upper()


def _parse_h2h(outcomes, home_norm, away_norm, norm) -> dict:
    prices = {}
    for o in outcomes or []:
        n = norm(o.get("name"))
        if n == home_norm:
            prices["home"] = _valid_price(o.get("price"))
        elif n == away_norm:
            prices["away"] = _valid_price(o.get("price"))
    if prices.get("home") is None or prices.get("away") is None:
        return {k: None for k in _ML_FIELDS}
    return {"home_ml_odds": prices["home"], "away_ml_odds": prices["away"]}


def _parse_spreads(outcomes, home_norm, away_norm, norm) -> dict:
    none = {k: None for k in _SPREAD_FIELDS}
    home = away = None
    for o in outcomes or []:
        n = norm(o.get("name"))
        if n == home_norm:
            home = o
        elif n == away_norm:
            away = o
    if home is None or away is None:
        return none
    h_line, a_line = _valid_line(home.get("point")), _valid_line(away.get("point"))
    h_price, a_price = _valid_price(home.get("price")), _valid_price(away.get("price"))
    if None in (h_line, a_line, h_price, a_price) or h_line != -a_line:
        return none
    return {"spread": h_line, "spread_home_odds": h_price, "spread_away_odds": a_price}


def _parse_totals(outcomes) -> dict:
    none = {k: None for k in _TOTAL_FIELDS}
    over = under = None
    for o in outcomes or []:
        name = str(o.get("name") or "").strip().lower()
        if name == "over":
            over = o
        elif name == "under":
            under = o
    if over is None or under is None:
        return none
    o_pt, u_pt = _valid_line(over.get("point")), _valid_line(under.get("point"))
    o_price, u_price = _valid_price(over.get("price")), _valid_price(under.get("price"))
    if None in (o_pt, u_pt, o_price, u_price) or o_pt != u_pt:
        return none
    return {"total": o_pt, "over_odds": o_price, "under_odds": u_price}


def parse_odds_api_live_event(
    event: dict,
    home_norm: str,
    away_norm: str,
    bookmaker_key: str,
    norm: Callable[[Any], Any],
) -> Optional[dict]:
    """Parse one Odds API /odds event for the pinned bookmaker.

    Returns None if the pinned bookmaker is absent. Otherwise returns the quote dict (without
    fetched_at / as_of, which the fetch layer adds) plus `market_last_update`. A market that is
    absent or fails any rule has all its fields None (D-05).
    """
    book = None
    for b in (event or {}).get("bookmakers") or []:
        if b.get("key") == bookmaker_key:
            book = b
            break
    if book is None:
        return None

    markets = {m.get("key"): m for m in (book.get("markets") or [])}
    h2h, spreads, totals = markets.get("h2h"), markets.get("spreads"), markets.get("totals")

    quote: dict = {"source": SOURCE_ODDS_API, "provider": book.get("title")}
    quote.update(_parse_h2h(h2h.get("outcomes"), home_norm, away_norm, norm) if h2h else {k: None for k in _ML_FIELDS})
    quote.update(_parse_spreads(spreads.get("outcomes"), home_norm, away_norm, norm) if spreads else {k: None for k in _SPREAD_FIELDS})
    quote.update(_parse_totals(totals.get("outcomes")) if totals else {k: None for k in _TOTAL_FIELDS})
    # Market-level timestamps only; the bookmaker-level field is deprecated by the provider.
    quote["market_last_update"] = {
        "moneyline": _parse_ts(h2h.get("last_update")) if h2h else None,
        "spread": _parse_ts(spreads.get("last_update")) if spreads else None,
        "over_under": _parse_ts(totals.get("last_update")) if totals else None,
    }
    return quote


def live_price(quote: dict, market: str, pick: str, home_abbr, away_abbr):
    """Return (home_line, american_odds) like parlay.current_leg_price, from the pick's OWN side.

    No fallback between sides: a missing side price means (line, None)/(None, None).
    """
    if market == "moneyline":
        if _eq(pick, home_abbr):
            return None, quote.get("home_ml_odds")
        if _eq(pick, away_abbr):
            return None, quote.get("away_ml_odds")
        return None, None
    if market == "spread":
        if _eq(pick, home_abbr):
            return quote.get("spread"), quote.get("spread_home_odds")
        if _eq(pick, away_abbr):
            return quote.get("spread"), quote.get("spread_away_odds")
        return None, None
    if market == "over_under":
        p = str(pick or "").strip().upper()
        if p == "OVER":
            return quote.get("total"), quote.get("over_odds")
        if p == "UNDER":
            return quote.get("total"), quote.get("under_odds")
        return None, None
    return None, None


@dataclass(frozen=True)
class LiveLimits:
    """Freshness numbers, injected by the data layer from settings (no defaults here)."""

    odds_api: timedelta  # max age of a market's own last_update
    max_future_skew: timedelta  # clock-skew tolerance for an as_of ahead of `now`


def is_quote_fresh(source, as_of, now, limits: LiveLimits) -> bool:
    """Fail closed: unknown source, missing as_of, too far in the future, or too old -> False."""
    if source != SOURCE_ODDS_API or as_of is None:
        return False
    if as_of > now + limits.max_future_skew:
        return False
    if as_of >= now:
        return True  # ahead of now within tolerance counts as age 0
    return now - as_of <= limits.odds_api


def derive_as_of(source, market_last_update) -> Optional[datetime]:
    """The single place "line time" is defined: the market's own last_update (Odds API only)."""
    if source == SOURCE_ODDS_API:
        return market_last_update
    return None


def assert_market_open(quote: dict, market: str) -> bool:
    """True only if every field of that market is present (D-05: closed per market)."""
    fields = {"moneyline": _ML_FIELDS, "spread": _SPREAD_FIELDS, "over_under": _TOTAL_FIELDS}.get(market)
    if fields is None:
        return False
    return all(quote.get(f) is not None for f in fields)
