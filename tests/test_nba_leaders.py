"""build_leaders on the throwaway Postgres database (Phase 19, HUB-02 / HUB-04)."""
import itertools
from datetime import datetime, timedelta

import pytest

from src.models import Game, PlayerGameStat
from src.nba_analytics.read_leaders import FLOOR_TEXT, build_leaders
from tests.test_nba_read_windows import SEASON, add_game, add_player

DAY0 = datetime(2025, 11, 1)
_ids = itertools.count(1)


def seed(db, espn_id, *, games=20, minutes=25.0, pts=20, ast=4, fga=14, fta=5, pts_odd=None, fga_odd=None,
         last_minutes=None, name=None, abbr="BOS"):
    """A player with ``games`` rollup games. ``*_odd`` values apply to odd game numbers."""
    p = add_player(db, espn_id, name=name)
    p.current_team_abbr = abbr
    for g in range(1, games + 1):
        odd = g % 2 == 1
        m = last_minutes if (last_minutes is not None and g == games) else minutes
        add_game(db, p, 9_000_000 + next(_ids), date=DAY0 + timedelta(days=g), minutes=m,
                 pts=pts_odd if (odd and pts_odd is not None) else pts,
                 fga=fga_odd if (odd and fga_odd is not None) else fga, fta=fta, ast=ast)
    db.flush()
    return p


def add_stat_line(db, player, g, *, reb, minutes=25.0, dnp=False, season=SEASON, date=None):
    game = Game(espn_id=f"lg{next(_ids)}", sport="nba", season=season, season_type=2,
                game_date=date or DAY0 + timedelta(days=g))
    db.add(game)
    db.flush()
    db.add(PlayerGameStat(player_id=player.id, game_id=game.id, sport="nba", season=season, season_type=2,
                          game_date=game.game_date, min=minutes, reb=reb, did_not_play=dnp, team_abbr="BOS"))
    db.flush()


def cat(payload, key):
    return next(c for c in payload["categories"] if c["key"] == key)


def test_floor_boundary_499_vs_500(pg_session):
    db = pg_session
    seed(db, 1, pts=30)  # 20 x 25 = 500 minutes
    seed(db, 2, pts=40, games=20, last_minutes=24.0)  # 499 minutes
    ppg = cat(build_leaders(db, SEASON), "ppg")
    assert [r["espn_id"] for r in ppg["rows"]] == ["1"]
    assert ppg["rank_of"] == 1 and ppg["rows"][0]["value"] == pytest.approx(30.0)
    assert ppg["rows"][0]["games"] == 20 and ppg["rows"][0]["team_abbr"] == "BOS"


def test_ts_pct_is_pooled_not_mean_of_games(pg_session):
    db = pg_session
    # odd games 30 pts on 10 FGA (1.5), even games 10 pts on 30 FGA (0.167): pooled 400 / 800 = 0.5
    seed(db, 1, pts=10, fga=30, fta=0, pts_odd=30, fga_odd=10)
    seed(db, 2, pts=0, fga=0, fta=0)  # no attempts: never a TS% leader
    payload = build_leaders(db, SEASON)
    ts = cat(payload, "ts_pct")
    assert ts["rows"][0]["value"] == pytest.approx(0.5)
    assert [r["espn_id"] for r in ts["rows"]] == ["1"] and ts["rank_of"] == 1
    assert cat(payload, "ppg")["rank_of"] == 2  # still a points qualifier


def test_top_five_ties_share_a_rank_and_rank_of(pg_session):
    db = pg_session
    for espn, ast in zip(range(1, 8), (9, 7, 7, 6, 5, 3, 2)):
        seed(db, espn, ast=ast)
    apg = cat(build_leaders(db, SEASON), "apg")
    assert apg["rank_of"] == 7 and len(apg["rows"]) == 5
    assert [r["rank"] for r in apg["rows"]] == [1, 2, 2, 4, 5]
    assert [r["value"] for r in apg["rows"]] == [9.0, 7.0, 7.0, 6.0, 5.0]
    ids = [r["player_id"] for r in apg["rows"][1:3]]
    assert ids == sorted(ids)  # tie broken by player id ascending


def test_rpg_comes_from_player_game_stats(pg_session):
    db = pg_session
    both = seed(db, 1, name="Both")
    rollup_only = seed(db, 2, name="RollupOnly")
    for g in range(1, 21):
        add_stat_line(db, both, g, reb=8)
    add_stat_line(db, both, 21, reb=30, dnp=True)  # did not play: ignored
    add_stat_line(db, both, 22, reb=30, season=2024, date=datetime(2024, 11, 5))  # outside the season window
    payload = build_leaders(db, SEASON)
    rpg = cat(payload, "rpg")
    assert [r["espn_id"] for r in rpg["rows"]] == ["1"] and rpg["rank_of"] == 1
    assert rpg["rows"][0]["value"] == pytest.approx(8.0) and rpg["rows"][0]["games"] == 20
    assert rollup_only.espn_id not in {r["espn_id"] for r in rpg["rows"]}
    for key in ("ppg", "apg"):
        assert {"1", "2"} == {r["espn_id"] for r in cat(payload, key)["rows"]}
    # TS% also needs 300 shot attempts; these seeded lines may fall short, so only the source is checked
    assert {r["espn_id"] for r in cat(payload, "ts_pct")["rows"]} <= {"1", "2"}


def test_rpg_floor_uses_stat_minutes(pg_session):
    db = pg_session
    p = seed(db, 1)
    for g in range(1, 20):  # 19 x 25 = 475 minutes < 500
        add_stat_line(db, p, g, reb=8)
    assert cat(build_leaders(db, SEASON), "rpg")["rows"] == []


def test_row_shape_and_category_order(pg_session):
    db = pg_session
    seed(db, 1, name="Solo")
    payload = build_leaders(db, SEASON)
    assert payload["floor_minutes"] == 500 and payload["floor_text"] == FLOOR_TEXT
    assert [c["key"] for c in payload["categories"]] == ["ppg", "ts_pct", "apg", "rpg"]
    row = cat(payload, "ppg")["rows"][0]
    assert set(row) == {"rank", "player_id", "espn_id", "name", "team_abbr", "value", "games"}
    assert row["name"] == "Solo" and row["rank"] == 1


def test_no_qualifiers_returns_four_empty_categories(pg_session):
    payload = build_leaders(pg_session, SEASON)
    assert [c["key"] for c in payload["categories"]] == ["ppg", "ts_pct", "apg", "rpg"]
    assert all(c["rows"] == [] and c["rank_of"] == 0 for c in payload["categories"])
    assert all(c["rows"] == [] for c in build_leaders(pg_session, None)["categories"])


def test_ts_pct_requires_shot_volume():
    from src.nba_analytics import read_leaders
    assert read_leaders.TS_MIN_FGA == 300
    assert "300 shot attempts" in read_leaders.FLOOR_TEXT
