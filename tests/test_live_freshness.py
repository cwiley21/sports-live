"""Live betting settings defaults and the pure freshness gate (Phase 10, plan 02)."""
from src.config.settings import Settings


def _default(name):
    return Settings.model_fields[name].default


def test_live_settings_match_recorded_decisions():
    assert _default("live_max_age_odds_api_seconds") == 45
    assert _default("live_espn_enabled") is False
    assert _default("live_source_order") == "odds_api"
    assert _default("live_sports") == "nfl,nba,mlb"
    assert _default("live_odds_api_bookmaker") == "draftkings"
    assert _default("live_odds_api_credit_cap_per_month") == 250
    assert _default("live_refresh_min_interval_seconds") == 40
    assert _default("live_display_reuse_seconds") == 40
    assert _default("live_clock_skew_tolerance_seconds") == 5


def test_no_espn_age_settings():
    assert "live_max_age_espn_seconds" not in Settings.model_fields
    assert "live_espn_age_basis" not in Settings.model_fields


# ---- freshness gate (injected clock, literal limits) ----
from datetime import datetime, timedelta  # noqa: E402

import pytest  # noqa: E402

from src.core.live_odds import (  # noqa: E402
    SOURCE_ODDS_API,
    LiveLimits,
    assert_market_open,
    derive_as_of,
    is_quote_fresh,
)

NOW = datetime(2026, 11, 3, 12, 0, 0)


def _limits(skew=5):
    return LiveLimits(odds_api=timedelta(seconds=45), max_future_skew=timedelta(seconds=skew))


@pytest.mark.parametrize("sport", ["nfl", "nba", "mlb"])
@pytest.mark.parametrize("age,expected", [(0, True), (30, True), (45, True), (46, False)])
def test_age_boundaries(sport, age, expected):
    assert is_quote_fresh(SOURCE_ODDS_API, NOW - timedelta(seconds=age), NOW, _limits()) is expected


def test_future_skew_tolerance():
    assert is_quote_fresh(SOURCE_ODDS_API, NOW + timedelta(seconds=5), NOW, _limits(5)) is True
    assert is_quote_fresh(SOURCE_ODDS_API, NOW + timedelta(seconds=6), NOW, _limits(5)) is False
    assert is_quote_fresh(SOURCE_ODDS_API, NOW + timedelta(seconds=1), NOW, _limits(0)) is False


@pytest.mark.parametrize("sport", ["nfl", "nba", "mlb"])
@pytest.mark.parametrize("source", ["bogus", "espn", None])
def test_unknown_source_fails_closed(sport, source):
    assert is_quote_fresh(source, NOW, NOW, _limits()) is False


def test_missing_as_of_fails_closed():
    assert is_quote_fresh(SOURCE_ODDS_API, None, NOW, _limits()) is False


def test_derive_as_of():
    ts = datetime(2026, 11, 3, 11, 59, 0)
    assert derive_as_of(SOURCE_ODDS_API, ts) == ts
    assert derive_as_of(SOURCE_ODDS_API, None) is None
    assert derive_as_of("espn", ts) is None
    assert derive_as_of("bogus", ts) is None


def test_assert_market_open():
    q = {"home_ml_odds": None, "away_ml_odds": None, "spread": -3.5,
         "spread_home_odds": -110, "spread_away_odds": -110,
         "total": 40.5, "over_odds": None, "under_odds": -110}
    assert assert_market_open(q, "moneyline") is False
    assert assert_market_open(q, "spread") is True
    assert assert_market_open(q, "over_under") is False
    assert assert_market_open(q, "player_prop") is False
