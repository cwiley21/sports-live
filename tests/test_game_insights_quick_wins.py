"""Tests for Track 2 Quick Wins in src/api/game_insights.py (Postgres-backed)."""
from datetime import datetime, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from src.api import game_insights
from src.core.database import get_db
from src.models import Game, NflverseGame, Player, PlayerGameStat, PlayerProp, RatingFit, RatingValue


@pytest.fixture
def insights_client(pg_session):
    app = FastAPI()
    app.include_router(game_insights.router)

    def _override_db():
        yield pg_session

    app.dependency_overrides[get_db] = _override_db
    return TestClient(app)


def test_props_insights_matchup_rank_and_h2h(pg_session, insights_client):
    # Two completed NFL games in 2026 + one upcoming game for props
    g1 = Game(
        espn_id="401001", sport="nfl", season=2026, season_type=2, week=1,
        game_date=datetime(2026, 9, 10), home_team_id="21", home_team_abbr="PHI",
        away_team_id="6", away_team_abbr="DAL", completed=True, state="post",
    )
    g2 = Game(
        espn_id="401002", sport="nfl", season=2026, season_type=2, week=2,
        game_date=datetime(2026, 9, 17), home_team_id="2", home_team_abbr="BUF",
        away_team_id="6", away_team_abbr="DAL", completed=True, state="post",
    )
    g_hist = Game(
        espn_id="400900", sport="nfl", season=2025, season_type=2, week=10,
        game_date=datetime(2025, 11, 10), home_team_id="21", home_team_abbr="PHI",
        away_team_id="6", away_team_abbr="DAL", completed=True, state="post",
    )
    g_next = Game(
        espn_id="401003", sport="nfl", season=2026, season_type=2, week=3,
        game_date=datetime(2026, 9, 24), home_team_id="21", home_team_abbr="PHI",
        away_team_id="6", away_team_abbr="DAL", completed=False, state="pre",
    )
    pg_session.add_all([g1, g2, g_hist, g_next])
    pg_session.flush()

    wr_dal = Player(
        espn_id="p_wr1", sport="nfl", name="CeeDee Lamb", position_abbr="WR",
        current_team_id="6", current_team_abbr="DAL",
    )
    wr_phi = Player(
        espn_id="p_wr2", sport="nfl", name="A.J. Brown", position_abbr="WR",
        current_team_id="21", current_team_abbr="PHI",
    )
    pg_session.add_all([wr_dal, wr_phi])
    pg_session.flush()

    # PHI allows 120 + 0? Wait: g1 (PHI allowed 120 to DAL WR) and g2 (BUF allowed 40 to DAL WR)
    # Also g1: DAL allowed 60 to PHI WR -> 3 distinct opponent defenses in 2026: PHI (120/g), DAL (60/g), BUF (40/g)
    pg_session.add_all([
        PlayerGameStat(
            player_id=wr_dal.id, game_id=g1.id, sport="nfl", season=2026, season_type=2,
            game_date=g1.game_date, team_id="6", team_abbr="DAL",
            opponent_team_id="21", opponent_abbr="PHI", rec_yds=120, rec=8, did_not_play=False,
        ),
        PlayerGameStat(
            player_id=wr_dal.id, game_id=g2.id, sport="nfl", season=2026, season_type=2,
            game_date=g2.game_date, team_id="6", team_abbr="DAL",
            opponent_team_id="2", opponent_abbr="BUF", rec_yds=40, rec=4, did_not_play=False,
        ),
        PlayerGameStat(
            player_id=wr_dal.id, game_id=g_hist.id, sport="nfl", season=2025, season_type=2,
            game_date=g_hist.game_date, team_id="6", team_abbr="DAL",
            opponent_team_id="21", opponent_abbr="PHI", rec_yds=80, rec=6, did_not_play=False,
        ),
        PlayerGameStat(
            player_id=wr_phi.id, game_id=g1.id, sport="nfl", season=2026, season_type=2,
            game_date=g1.game_date, team_id="21", team_abbr="PHI",
            opponent_team_id="6", opponent_abbr="DAL", rec_yds=60, rec=5, did_not_play=False,
        ),
    ])

    # Prop with empty team (matches real DB where player_props.team == '')
    pg_session.add(
        PlayerProp(
            game_id="401003", sport="nfl", player_id="CeeDee Lamb", player_name="CeeDee Lamb",
            team="", stat_type="player_reception_yds", line=85.5,
        )
    )
    pg_session.commit()

    res = insights_client.get("/analytics/props/insights", params={"sport": "nfl"})
    assert res.status_code == 200
    entry = res.json()["insights"]["401003|CeeDee Lamb|player_reception_yds"]
    assert entry["opp_abbr"] == "PHI"
    # Ranks ascending by avg allowed: BUF (40)=1, DAL (60)=2, PHI (120)=3
    assert entry["opp_rank"] == 3
    assert entry["opp_rank_of"] == 3
    assert entry["opp_avg_allowed"] == 120.0
    assert entry["opp_pos"] == "WR"
    # H2H vs PHI across 2026 (120) and 2025 (80) = 100.0 over 2g
    assert entry["h2h_games"] == 2
    assert entry["h2h_avg"] == 100.0
    assert entry["l5_hits"] == [0, 1]
    assert entry["season_hits"] == 1
    assert entry["season_games"] == 2


def test_nfl_team_rating_trajectory(pg_session, insights_client):
    teams = {
        "PHI": (0.04, -0.03, 0.02, -0.01),
        "LAR": (0.02, 0.01, -0.01, 0.02),
        "DAL": (-0.03, 0.04, -0.02, 0.03),
    }
    for wk in range(1, 7):
        fit = RatingFit(
            sport="nfl", kind="ridge_epa", season=2026, week=wk,
            cutoff_utc=datetime(2026, 9, wk, tzinfo=timezone.utc), alpha=200.0,
        )
        pg_session.add(fit)
        pg_session.flush()
        bump = 0.005 * (wk - 1)
        for t, (po, pd, ro, rd) in teams.items():
            delta = bump if t == "LAR" else 0.0
            pg_session.add(RatingValue(fit_id=fit.id, team=t, unit="pass", off_value=po + delta, def_value=pd))
            pg_session.add(RatingValue(fit_id=fit.id, team=t, unit="rush", off_value=ro + delta, def_value=rd))
    pg_session.commit()

    # Pass nflverse alias 'LA' -> normalizes to 'LAR'
    res = insights_client.get("/analytics/nfl/teams/LA/rating-trajectory")
    assert res.status_code == 200
    body = res.json()
    assert body["team"] == "LAR"
    assert body["season"] == 2026
    assert body["seasons"] == [2026]
    pts = body["points"]
    assert [p["week"] for p in pts] == [1, 2, 3, 4, 5, 6]
    # W1 LAR net: ((0.02 - 0.01) + (-0.01 - 0.02)) / 2 = (0.01 - 0.03)/2 = -0.01
    assert pts[0]["net_epa"] == -0.01
    assert pts[-1]["net_epa"] == 0.015
    assert body["summary"]["compare_week"] == 2
    assert body["summary"]["net_delta_4w"] == round(pts[-1]["net_epa"] - pts[1]["net_epa"], 4)
    assert body["summary"]["current_rank"] <= 3

    miss = insights_client.get("/analytics/nfl/teams/KC/rating-trajectory")
    assert miss.status_code == 200
    assert miss.json()["points"] == []


def test_nfl_game_context_team_trends_splits_and_fallback(pg_session, insights_client):
    # Target game in 2026 Week 2 (so 2026 only has 1 prior game -> falls back to 2024-2026)
    target = NflverseGame(
        game_id="2026_02_DAL_PHI", season=2026, season_type="REG", week=2,
        home_team="PHI", away_team="DAL", espn="401999",
        roof="outdoors", home_rest=7, away_rest=4, home_spread=-3.5, total_line=46.5,
    )
    # 2026 W1 (completed, prior to W2): PHI away favorite outdoors, normal rest -> covers & over
    g_2026_w1 = NflverseGame(
        game_id="2026_01_PHI_NYG", season=2026, season_type="REG", week=1,
        home_team="NYG", away_team="PHI", home_score=17, away_score=31,
        home_spread=4.5, total_line=44.5, roof="outdoors", home_rest=7, away_rest=10,
    )
    # 2025 games for PHI
    g_2025_dome = NflverseGame(
        game_id="2025_05_PHI_MIN", season=2025, season_type="REG", week=5,
        home_team="MIN", away_team="PHI", home_score=24, away_score=20,
        home_spread=2.5, total_line=44.0, roof="dome", home_rest=7, away_rest=6,
    )
    g_2025_home = NflverseGame(
        game_id="2025_06_DAL_PHI", season=2025, season_type="REG", week=6,
        home_team="PHI", away_team="DAL", home_score=28, away_score=21,
        home_spread=-7.0, total_line=49.0, roof="outdoors", home_rest=10, away_rest=7,
    )
    # Future game in 2026 W3 must NOT leak into trends
    g_future = NflverseGame(
        game_id="2026_03_PHI_BUF", season=2026, season_type="REG", week=3,
        home_team="BUF", away_team="PHI", home_score=40, away_score=10,
        home_spread=-3.0, total_line=45.0, roof="outdoors", home_rest=7, away_rest=7,
    )
    pg_session.add_all([target, g_2026_w1, g_2025_dome, g_2025_home, g_future])
    pg_session.commit()

    res = insights_client.get("/analytics/nfl/games/401999/context")
    assert res.status_code == 200
    trends = res.json()["team_trends"]
    phi = trends["home"]
    assert phi["team"] == "PHI"
    assert phi["season_span"] == "2025–2026"
    assert phi["games"] == 3
    # ATS: W1 (away -4.5, won by 14 -> W), 2025_05 (away -2.5, lost by 4 -> L), 2025_06 (home -7, won by 7 -> P)
    assert phi["overall"]["ats"] == {"w": 1, "l": 1, "p": 1, "pct": 50.0}
    # O/U: W1 (48 > 44.5 -> O), 2025_05 (44 == 44.0 -> P), 2025_06 (49 == 49.0 -> P)
    assert phi["overall"]["ou"] == {"o": 1, "u": 0, "p": 2, "over_pct": 100.0}
    assert phi["splits"]["dome"]["games"] == 1
    assert phi["splits"]["short_rest"]["games"] == 1
    assert phi["splits"]["rest_edge"]["games"] == 2

    dal = trends["away"]
    assert dal["team"] == "DAL"
    assert dal["season_span"] == "2025"
    assert dal["games"] == 1
    assert dal["splits"]["underdog"]["ats"] == {"w": 0, "l": 0, "p": 1, "pct": None}
