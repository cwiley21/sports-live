"""Pure SGP logic tests (payout table, settlement, leg evaluation, market map)."""
import pytest

from src.config.settings import settings
from src.core import sgp
from src.core.sgp import (
    STAT_COLUMNS,
    UNSUPPORTED_MARKETS,
    all_hit_profit_multiplier,
    evaluate_leg,
    is_supported_market,
    payout_tables_json,
    payout_total,
    settle_entry,
    stat_value,
    tier_preview,
    valid_leg_count,
)

H, M, V = "hit", "miss", "void"


def _p(play, legs, wager=100):
    r = settle_entry(play, legs)
    return r, r.profit(wager)


def test_power_all_hit():
    r, p = _p("power", [H, H, H])
    assert (r.status, r.total_multiplier, p) == ("win", 5, 400)


def test_power_miss():
    r, p = _p("power", [H, H, M])
    assert (r.status, r.total_multiplier, p) == ("loss", 0, -100)


def test_power_void_reprices():
    r, _ = _p("power", [H, H, V])
    assert (r.status, r.total_multiplier, r.effective_legs) == ("win", 3, 2)


def test_power_refund():
    r, p = _p("power", [H, V, V])
    assert r.status == "refund" and r.total_multiplier == 1.0 and p == 0


def test_flex5():
    r, p = _p("flex", [H] * 5)
    assert (r.status, r.total_multiplier, p) == ("win", 10, 900)
    r, p = _p("flex", [H] * 4 + [M])
    assert (r.status, r.total_multiplier, p) == ("win", 2, 100)
    r, p = _p("flex", [H] * 3 + [M] * 2)
    assert (r.status, r.total_multiplier, p) == ("loss", 0.4, -60)
    r, p = _p("flex", [H] * 2 + [M] * 3)
    assert (r.status, r.total_multiplier, p) == ("loss", 0, -100)


def test_flex_void_reprice_and_refund():
    r, p = _p("flex", [H] * 4 + [V])
    assert (r.status, r.total_multiplier, p) == ("win", 5, 400)
    r, _ = _p("flex", [H, H, V])
    assert r.status == "refund"
    assert r.note == "Voided leg dropped Flex below 3 legs - refunded"
    assert _p("flex", [H, H, V, V])[0].status == "refund"
    assert _p("flex", [V] * 4)[0].status == "refund"
    assert _p("power", [V, V])[0].status == "refund"


def test_tier_tables():
    for n, hits, tot in [(6, 6, 25), (6, 5, 2), (6, 4, 0.4), (6, 3, 0),
                         (4, 4, 5), (4, 3, 1.5), (4, 2, 0),
                         (3, 3, 2.25), (3, 2, 1.25), (3, 1, 0)]:
        assert payout_total("flex", n, hits) == tot
    assert payout_total("power", 6, 6) == 40
    assert all_hit_profit_multiplier("power", 3) == 4
    assert all_hit_profit_multiplier("flex", 5) == 9


def test_evaluate_leg():
    assert evaluate_leg("more", 27.5, 31) == "hit"
    assert evaluate_leg("less", 27.5, 31) == "miss"
    assert evaluate_leg("more", 25.0, 25.0) == "void"
    assert evaluate_leg("less", 25.0, 25.0) == "void"
    assert evaluate_leg("more", 25.0, None) == "void"
    with pytest.raises(ValueError):
        evaluate_leg("over", 1.0, 2)


def test_pending_raises():
    with pytest.raises(ValueError):
        settle_entry("power", [H, "pending"])


def test_stat_value_and_support():
    row = {"pts": 20, "reb": 5, "ast": 7, "blk": None}
    assert stat_value("nba", "player_points_rebounds_assists", row.get) == 32
    assert stat_value("nba", "player_blocks_steals", row.get) is None
    assert stat_value("nba", "nope", row.get) is None
    assert not is_supported_market("nba", "player_first_basket")
    assert not is_supported_market("mlb", "batter_doubles")
    assert not is_supported_market("nfl", "player_anytime_td")
    assert not is_supported_market("nfl", "player_tackles_assists")
    assert is_supported_market("nba", "player_points")
    assert is_supported_market("mlb", "batter_hits")
    assert is_supported_market("mlb", "batter_home_runs")
    assert STAT_COLUMNS["nfl"]["player_field_goals"] == ("kick_fgm",)
    assert STAT_COLUMNS["nba"]["player_field_goals"] == ("fgm",)


def test_tier_preview():
    assert tier_preview("flex", 5, 100) == [
        {"hits": 5, "total": 1000, "profit": 900},
        {"hits": 4, "total": 200, "profit": 100},
        {"hits": 3, "total": 40, "profit": -60},
    ]
    assert tier_preview("power", 3, 100) == [{"hits": 3, "total": 500, "profit": 400}]


def test_valid_leg_count():
    assert valid_leg_count("power", 2) and not valid_leg_count("power", 7)
    assert valid_leg_count("flex", 3) and not valid_leg_count("flex", 2)


def test_payout_tables_json():
    j = payout_tables_json()
    assert j["power"]["2"] == 3
    assert j["flex"]["3"] == {"3": 2.25, "2": 1.25}


def test_mapped_columns_exist():
    from src.models import PlayerGameStat

    for sport, m in STAT_COLUMNS.items():
        for market, cols in m.items():
            for c in cols:
                assert hasattr(PlayerGameStat, c), (sport, market, c)


@pytest.mark.parametrize("sport", ["nfl", "nba", "mlb"])
def test_settings_markets_covered(sport):
    keys = [k.strip() for k in getattr(settings, f"odds_api_player_markets_{sport}").split(",") if k.strip()]
    for k in keys:
        mapped = k in STAT_COLUMNS[sport]
        unsup = k in UNSUPPORTED_MARKETS[sport]
        assert mapped != unsup, (sport, k)


def test_no_forbidden_imports():
    src = open(sgp.__file__, encoding="utf-8").read()
    for bad in ("import main", "from main", "sqlalchemy", "src.models"):
        assert bad not in src
