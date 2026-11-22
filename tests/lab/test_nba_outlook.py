"""NBA matchup outlook: arithmetic on a hand-built fit, degradation, public route, guards."""
import ast
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import select, text

from src.api import nba_analytics
from src.lab.nba import outlook as nba_outlook
from src.models import Game, GameOdds, RatingFit
from tests.lab._nba_helpers import SEASON, seed_nba_league

URL = "/analytics/nba/games/{}/outlook"
NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
FORBIDDEN = {"intercept", "alpha", "off", "def", "params_json", "coefficients", "fit_json", "features_json",
             "resid_sd_margin", "resid_sd_total", "pace_map", "version"}

PARAMS = {
    "version": 1, "intercept": 110.0, "home": 2.5, "alpha": 100.0, "n_games": 24,
    "off": {"101": 6.0, "102": 2.0, "103": -3.0, "104": -5.0},
    "def": {"101": -4.0, "102": -1.0, "103": 2.0, "104": 3.0},
    "pace": {"101": 100.0, "102": 98.0, "103": 96.0, "104": 102.0},
    "games": {"101": 12, "102": 12, "103": 12, "104": 12},
    "resid_sd_margin": 11.0, "resid_sd_total": 17.0,
}


def _keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from _keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _keys(v)


@pytest.fixture
def env(lab_db, lab_client, monkeypatch):
    monkeypatch.setattr(nba_analytics, "_outlook_now", lambda: NOW)
    league = seed_nba_league(lab_db)
    lab_db.commit()
    espn = league.unplayed[0]
    game = lab_db.execute(select(Game).where(Game.sport == "nba", Game.espn_id == espn)).scalar_one()
    return lab_db, lab_client, espn, game


def _store_fit(db, game, params=PARAMS):
    cutoff = game.game_date.replace(tzinfo=timezone.utc) - timedelta(days=3)
    db.add(RatingFit(sport="nba", kind="ridge_ppp", season=SEASON, week=202649, cutoff_utc=cutoff,
                     alpha=params["alpha"], n_games=params["n_games"], params_json=params))
    db.commit()
    return cutoff


def test_projection_arithmetic_matches_the_stored_fit(env):
    db, _, espn, game = env
    _store_fit(db, game)
    out = nba_outlook.build_nba_outlook(db, espn, game.game_date.replace(tzinfo=timezone.utc))
    h, a = game.home_team_id, game.away_team_id
    poss = (PARAMS["pace"][h] + PARAMS["pace"][a]) / 2
    home_pts = (110.0 + 2.5 + PARAMS["off"][h] + PARAMS["def"][a]) * poss / 100
    away_pts = (110.0 + PARAMS["off"][a] + PARAMS["def"][h]) * poss / 100
    p = out["projection"]
    assert p["possessions"] == pytest.approx(poss, abs=1e-6)
    assert p["home_pts"] == pytest.approx(home_pts, abs=1e-6)
    assert p["away_pts"] == pytest.approx(away_pts, abs=1e-6)
    assert p["margin_home"] == pytest.approx(home_pts - away_pts, abs=1e-6)
    assert p["total"] == pytest.approx(home_pts + away_pts, abs=1e-6)
    assert p["margin_hi"] - p["margin_lo"] == pytest.approx(2 * nba_outlook.Z_80 * 11.0, abs=1e-6)
    assert p["total_hi"] - p["total_lo"] == pytest.approx(2 * nba_outlook.Z_80 * 17.0, abs=1e-6)
    adj = out["adjusted"]
    assert adj["home"]["off_rating_adj"] == pytest.approx(110.0 + PARAMS["off"][h], abs=1e-6)
    assert adj["away"]["def_rating_adj"] == pytest.approx(110.0 + PARAMS["def"][a], abs=1e-6)
    assert adj["home"]["net_rating_adj"] == pytest.approx(adj["home"]["off_rating_adj"] - adj["home"]["def_rating_adj"])
    assert adj["home"]["pace"] == PARAMS["pace"][h]


def test_raw_rating_is_pooled_sums_before_the_training_bound(env):
    db, _, espn, game = env
    cutoff = _store_fit(db, game)
    out = nba_outlook.build_nba_outlook(db, espn, game.game_date.replace(tzinfo=timezone.utc))
    h = game.home_team_id
    bound = (cutoff - timedelta(hours=7)).replace(tzinfo=None)
    sums = db.execute(text(
        "SELECT SUM(pts), SUM(opp_pts), SUM(poss_game), COUNT(*) FROM nba_team_game "
        "WHERE team_id = :t AND game_date < :b"), {"t": h, "b": bound}).one()
    raw = out["adjusted"]["home"]
    assert raw["off_rating_raw"] == pytest.approx(100 * sums[0] / sums[2], abs=1e-6)
    assert raw["def_rating_raw"] == pytest.approx(100 * sums[1] / sums[2], abs=1e-6)
    assert raw["games"] == sums[3]


def test_missing_fit_and_missing_odds_give_null_blocks(env):
    db, _, espn, game = env
    out = nba_outlook.build_nba_outlook(db, espn, NOW)
    assert out == {"adjusted": None, "projection": None, "market": None}
    _store_fit(db, game)
    out = nba_outlook.build_nba_outlook(db, espn, game.game_date.replace(tzinfo=timezone.utc))
    assert out["market"] is None and out["projection"] is not None


def test_fit_with_a_cutoff_after_now_is_not_used(env):
    db, _, espn, game = env
    cutoff = _store_fit(db, game)
    assert nba_outlook.build_nba_outlook(db, espn, cutoff - timedelta(hours=1))["projection"] is None


def test_team_missing_from_the_fit_nulls_adjusted_and_projection(env):
    db, _, espn, game = env
    params = {**PARAMS, "off": {k: v for k, v in PARAMS["off"].items() if k != game.away_team_id}}
    _store_fit(db, game, params)
    out = nba_outlook.build_nba_outlook(db, espn, game.game_date.replace(tzinfo=timezone.utc))
    assert out["adjusted"] is None and out["projection"] is None


def test_market_block_total_and_no_vig_probability(env):
    db, _, espn, game = env
    db.add(GameOdds(game_id=espn, sport="nba", home_ml_odds=-110, away_ml_odds=-110, total=224.5,
                    source="espn", fetched_at=datetime(2026, 11, 29, 10, 0)))
    db.commit()
    m = nba_outlook.build_nba_outlook(db, espn, NOW)["market"]
    assert m["total_line"] == 224.5 and m["p_home_no_vig"] == pytest.approx(0.5)
    assert m["source"] == "espn" and m["fetched_at"].startswith("2026-11-29")


# ------------------------------------------------------------------ route

def test_route_returns_fixed_fields_and_headers_without_fit_internals(env):
    db, client, espn, game = env
    _store_fit(db, game)
    monkey_now = game.game_date.replace(tzinfo=timezone.utc)
    nba_analytics._outlook_now = lambda: monkey_now
    try:
        r = client.get(URL.format(espn))
    finally:
        nba_analytics._outlook_now = lambda: NOW
    assert r.status_code == 200
    assert r.headers["cache-control"] == "public, max-age=60"
    assert r.headers["vary"].startswith("Authorization, Cookie")
    body = r.json()
    assert set(body) == {"adjusted", "projection", "market"}
    assert body["projection"]["total"] > 0 and body["adjusted"]["home"]["off_rating_adj"] > 0
    assert not (set(_keys(body)) & FORBIDDEN)
    assert "sportradar" not in r.text.lower()


def test_unknown_game_is_200_with_null_blocks_and_malformed_id_is_422(env):
    _, client, _, _ = env
    r = client.get(URL.format("999999999"))
    assert r.status_code == 200 and r.json() == {"adjusted": None, "projection": None, "market": None}
    assert client.get(URL.format("abc")).status_code == 422
    assert client.get(URL.format("1234567890123")).status_code == 422


# ------------------------------------------------------------------ guards

def test_outlook_module_has_no_fitting_import():
    tree = ast.parse(Path("src/lab/nba/outlook.py").read_text(encoding="utf-8"))
    names = {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
    mods = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    mods |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert not any(m.startswith("sklearn") for m in mods)
    assert not names & {"fit_nba_ratings", "ensure_nba_fit", "refresh_nba_ratings", "RidgeCV"}
