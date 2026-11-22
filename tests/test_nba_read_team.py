"""build_team_page and build_roster on the throwaway Postgres database (Phase 14, NBAA-02).

The league: 30 teams (ids "1".."30") with 24 regular-season games each. Team t scores 100 + t and
allows 90 + 2t per 100 possessions, so team 30 has the best offense, team 1 the best defense
(lowest points allowed) and team 1 the best net rating (10 - t). Nothing here commits.
"""
import json
from datetime import datetime, timedelta

import pytest

from src.nba_analytics import derive
from src.nba_analytics.models import NbaTeamGame
from src.nba_analytics.read_team import build_team_page, rank_of_values
from src.nba_analytics.teams import TEAM_INFO
from src.nba_analytics.read_roster import build_roster
from tests.test_nba_read_windows import NOW, SEASON, add_game, add_player, put_value

DAY0 = datetime(2025, 11, 1)
GAMES = 24
TEAM_IDS = [str(i) for i in range(1, 31)]


def seed_team_games(db, *, games=GAMES, season=SEASON, season_type=2, pts_of=None, opp_of=None,
                    late_bonus=None, teams=None):
    """Team rows only. late_bonus = {team_id: points} added to the team's last five games."""
    pts_of = pts_of or (lambda t: 100 + t)
    opp_of = opp_of or (lambda t: 90 + 2 * t)
    for t in (teams or range(1, 31)):
        for g in range(1, games + 1):
            bonus = (late_bonus or {}).get(str(t), 0) if g > games - 5 else 0
            db.add(NbaTeamGame(
                game_id=season * 100000 + season_type * 10000 + t * 100 + g, team_id=str(t),
                opp_team_id=str(t % 30 + 1), season=season, season_type=season_type,
                game_date=DAY0 + timedelta(days=g), is_home=g % 2 == 0,
                fga=85, fgm=40, fg3m=12, fta=20, ftm=15, oreb=10, tov=10 + t % 5, pts=pts_of(t) + bonus,
                opp_fga=85, opp_fgm=38, opp_fg3m=10, opp_fta=20, opp_ftm=15, opp_oreb=10, opp_tov=12,
                opp_pts=opp_of(t), team_min=240, ot_periods=0, poss_game=100.0,
                calc_version=derive.CALC_VERSION))
    db.flush()


def put_team_values(db, metric, values, *, source="nba_stats", period=str(SEASON), sample=6800,
                    fetched_at=NOW):
    for team_id, value in values.items():
        put_value(db, metric, source, team_id, value, sample, period=period, fetched_at=fetched_at,
                  entity_type="team")


def rows_of(payload):
    return {r["key"]: r for g in payload["groups"] for r in g["rows"]}


def build(db, team="1", season=SEASON, st="REG", window="season", pinned=()):
    return build_team_page(db, team, season, st, window, pinned, now=NOW)


# ------------------------------------------------------------------ ranks

def test_rank_of_values_ties_share_a_rank_and_next_skips():
    assert rank_of_values({"a": 98, "b": 98, "c": 99}, lower_better=True) == {"a": 1, "b": 1, "c": 3}
    assert rank_of_values({"a": 98, "b": 98, "c": 99}) == {"a": 2, "b": 2, "c": 1}


def test_season_rows_rank_all_30_teams_with_defense_inverted(pg_session):
    db = pg_session
    seed_team_games(db)
    payload = build(db, team="1")
    assert payload["has_usable_group"] is True
    assert [g["key"] for g in payload["groups"]] == ["summary", "offense", "defense"]
    rows = rows_of(payload)
    assert set(rows) == {"team_net_rating", "pace", "team_off_rating", "team_efg_pct", "team_tov_rate",
                         "team_def_rating", "team_opp_efg_pct", "team_opp_tov_rate"}
    off, dfn, net = rows["team_off_rating"], rows["team_def_rating"], rows["team_net_rating"]
    assert off["value"] == pytest.approx(101.0) and off["rank"] == 30 and off["rank_of"] == 30
    # the team allowing the fewest points is rank 1 on defense
    assert dfn["value"] == pytest.approx(92.0) and dfn["rank"] == 1 and dfn["rank_of"] == 30
    assert net["value"] == pytest.approx(9.0) and net["rank"] == 1
    best_off = build(db, team="30")
    assert rows_of(best_off)["team_off_rating"]["rank"] == 1
    assert rows_of(best_off)["team_def_rating"]["rank"] == 30
    for row in rows.values():
        assert row["n"] == GAMES * 100 and row["n_unit"] == "possessions"
        assert row["source"] == "derived" and row["calc_version"] == derive.CALC_VERSION
        assert row["status"] == "usable" and row["definition"] and row["source_text"]
        assert row["cohort_size"] == 30 and row["cohort_unit"] == "teams"
        assert row["delta"] == pytest.approx(row["value"] - row["league_avg"])
        assert set(row["league_distribution"]) == {"mean", "sd", "min", "max"}
    assert off["league_avg"] == pytest.approx(115.5)  # mean of 101..130
    assert off["better"] is False and dfn["better"] is True
    assert rows["pace"]["better"] is None and rows["pace"]["direction"] == "descriptive"
    assert rows["team_tov_rate"]["direction"] == "lower_better"
    assert dfn["label"] == "Defensive rating allowed"
    # the derived net rating is exactly off minus def
    assert net["value"] == pytest.approx(off["value"] - dfn["value"])


def test_tied_teams_share_a_rank(pg_session):
    db = pg_session
    # teams 1 and 2 score the same; everyone else is distinct and below them
    seed_team_games(db, pts_of=lambda t: 140 if t in (1, 2) else 100 + t)
    assert rows_of(build(db, team="1"))["team_off_rating"]["rank"] == 1
    assert rows_of(build(db, team="2"))["team_off_rating"]["rank"] == 1
    assert rows_of(build(db, team="30"))["team_off_rating"]["rank"] == 3  # rank 2 is skipped


def test_tile_keys_and_pinned_first(pg_session):
    db = pg_session
    seed_team_games(db)
    assert build(db)["tile_keys"] == ["team_net_rating", "team_off_rating", "team_def_rating", "pace"]
    pinned = build(db, pinned=["team_opp_efg_pct", "nonsense", "team_def_rating"])
    assert pinned["pinned_keys"] == ["team_opp_efg_pct", "team_def_rating"]
    assert pinned["tile_keys"] == ["team_opp_efg_pct", "team_def_rating", "team_net_rating", "team_off_rating"]


# ------------------------------------------------------------------ windows

def test_l5_pools_each_teams_own_last_five_games(pg_session):
    db = pg_session
    seed_team_games(db, late_bonus={"1": 40})
    season_rows = rows_of(build(db, team="1"))
    l5 = build(db, team="1", window="l5")
    assert l5["window"] == "l5" and l5["window_games"] == 5 and l5["games_completed"] == GAMES
    assert [w["id"] for w in l5["windows"]] == ["l5", "l10", "season"]
    off = rows_of(l5)["team_off_rating"]
    assert off["value"] == pytest.approx(141.0) and off["rank"] == 1 and off["n"] == 500
    assert season_rows["team_off_rating"]["value"] == pytest.approx(101 + 40 * 5 / GAMES)
    assert season_rows["team_off_rating"]["rank"] == 22  # 109.3 beats teams 2-9 only
    assert l5["season_only_groups"] == ["lineups", "shots"]
    assert build(db, team="1", window="l10")["window_games"] == 10
    assert build(db)["season_only_groups"] == []


# ------------------------------------------------------------------ source choice

def full_trio(db, off_count=30, **kw):
    ids = TEAM_IDS[:off_count]
    put_team_values(db, "team_off_rating", {t: 200.0 - int(t) for t in ids}, **kw)
    put_team_values(db, "team_def_rating", {t: 100.0 + int(t) for t in TEAM_IDS}, **kw)
    put_team_values(db, "team_net_rating", {t: 50.0 - int(t) for t in TEAM_IDS}, **kw)


def test_nba_stats_used_when_all_30_teams_have_it(pg_session):
    db = pg_session
    seed_team_games(db)
    full_trio(db)
    payload = build(db, team="3")
    rows = rows_of(payload)
    off = rows["team_off_rating"]
    assert off["source"] == "nba_stats" and off["value"] == 197.0 and off["rank"] == 3
    assert off["n"] == 6800 and off["calc_version"] is None and off["source_text"] == "Source: stats.nba.com"
    assert rows["team_def_rating"]["source"] == "nba_stats" and rows["team_def_rating"]["rank"] == 3
    assert rows["team_net_rating"]["source"] == "nba_stats"
    assert rows["pace"]["source"] == "derived"  # no stats.nba.com pace stored at all
    assert payload["attribution"]["nba_stats"] is True
    # quadrant axes come from the same source
    teams = payload["teams"]
    assert {t["source"] for t in teams} == {"nba_stats"}
    assert next(t for t in teams if t["id"] == "3")["off_value"] == 197.0
    assert next(t for t in teams if t["id"] == "3")["def_value"] == 103.0
    # L5 and BOTH never use stats.nba.com
    assert rows_of(build(db, team="3", window="l5"))["team_off_rating"]["source"] == "derived"
    assert rows_of(build(db, team="3", st="BOTH"))["team_off_rating"]["source"] == "derived"


def test_29_of_30_nba_stats_teams_falls_back_to_derived(pg_session):
    db = pg_session
    seed_team_games(db)
    full_trio(db, off_count=29)  # team 30 has no stats.nba.com offensive rating
    payload = build(db, team="3")
    rows = rows_of(payload)
    assert rows["team_off_rating"]["source"] == "derived" and rows["team_off_rating"]["value"] == pytest.approx(103.0)
    # the rating trio and the quadrant move together, so no axis mixes sources
    assert rows["team_def_rating"]["source"] == "derived" and rows["team_net_rating"]["source"] == "derived"
    assert {t["source"] for t in payload["teams"]} == {"derived"}
    assert rows["team_off_rating"]["cohort_size"] == 30


def test_stale_nba_stats_falls_back_to_derived(pg_session):
    db = pg_session
    seed_team_games(db)
    full_trio(db, fetched_at=NOW - timedelta(days=30))
    assert rows_of(build(db, team="3"))["team_off_rating"]["source"] == "derived"


def test_sportradar_values_never_reach_the_payload(pg_session):
    db = pg_session
    seed_team_games(db)
    put_team_values(db, "team_off_rating", {t: 987.654 for t in TEAM_IDS}, source="sportradar")
    payload = build(db, team="3")
    text = json.dumps(payload, default=str)
    assert "sportradar" not in text and "987.654" not in text
    assert {r["source"] for r in rows_of(payload).values()} <= {"nba_stats", "derived"}


# ------------------------------------------------------------------ quadrant list

def test_teams_list_has_30_entries_sorted_by_abbr(pg_session):
    db = pg_session
    seed_team_games(db)
    teams = build(db)["teams"]
    assert len(teams) == 30
    assert [t["abbr"] for t in teams] == sorted(t["abbr"] for t in teams)
    by_id = {t["id"]: t for t in teams}
    assert by_id["30"]["off_rank"] == 1 and by_id["1"]["def_rank"] == 1 and by_id["30"]["def_rank"] == 30
    assert by_id["7"]["off_value"] == pytest.approx(107.0) and by_id["7"]["def_value"] == pytest.approx(104.0)
    assert all(t["usable"] and t["n"] == GAMES * 100 and t["source"] == "derived" for t in teams)
    assert by_id["1"]["team"]["abbr"] == TEAM_INFO["1"].abbr
    assert set(by_id["1"]["team"]) >= {"id", "abbr", "name", "color", "alternate_color", "logo", "logo_dark"}


def test_a_team_without_games_is_listed_but_not_usable(pg_session):
    db = pg_session
    seed_team_games(db, teams=range(1, 30))  # team 30 has no rows
    teams = {t["id"]: t for t in build(db)["teams"]}
    assert len(teams) == 30 and teams["30"]["usable"] is False and teams["30"]["off_value"] is None
    assert teams["30"]["off_rank"] is None
    assert rows_of(build(db))["team_off_rating"]["rank_of"] == 30


# ------------------------------------------------------------------ envelope, defaults, unknowns

def test_envelope_and_json(pg_session):
    db = pg_session
    seed_team_games(db)
    payload = build(db)
    assert payload["team"]["id"] == "1" and payload["team"]["name"] == TEAM_INFO["1"].name
    assert payload["season"] == SEASON and payload["season_label"] == "2025-26" and payload["seasons"] == [SEASON]
    assert payload["season_type"] == "REG" and payload["window"] == "season"
    assert payload["games_completed"] == GAMES and payload["window_games"] == GAMES
    assert payload["shots"] is None and payload["lineups"] == [] and [g["key"] for g in payload["roster"]] == ["guards", "forwards", "centers"]
    assert payload["takeaways"] == {"t4": None, "t5": None, "ts1": None}
    assert payload["attribution"]["derived_calc_version"] == derive.CALC_VERSION
    assert payload["attribution"]["nba_stats"] is False
    assert all(g["source_text"] for g in payload["groups"])
    json.dumps(payload)  # plain JSON: datetimes are ISO strings


def test_default_season_uses_the_20_game_rule(pg_session):
    db = pg_session
    seed_team_games(db)  # 2026 with 24 games
    seed_team_games(db, games=4, season=2027, teams=[1])  # a brand-new season with 4 games
    assert build(db, season=None)["season"] == SEASON
    assert build(db, season=2027)["season"] == 2027
    assert build(db, season=2027)["seasons"] == [2027, SEASON]


def test_default_season_falls_back_to_latest_season_with_any_games(pg_session):
    db = pg_session
    seed_team_games(db, games=6, teams=[5])  # no season reaches 20 games
    payload = build(db, team="5", season=None)
    assert payload["season"] == SEASON and payload["games_completed"] == 6
    # a season type the team has no games in is an empty page, not an error
    postseason = build(db, team="5", season=None, st="POST")
    assert postseason["games_completed"] == 0 and postseason["has_usable_group"] is False
    no_data = build(db, team="6", season=None)
    assert no_data["season"] is None and no_data["has_usable_group"] is False and no_data["teams"] == []


def test_unknown_and_non_current_teams_return_none(pg_session):
    db = pg_session
    seed_team_games(db)
    for team in ("38", "999", "0", "", "abc"):
        assert build(db, team=team) is None


def test_team_without_usable_rows(pg_session):
    db = pg_session
    seed_team_games(db, teams=range(1, 30))
    nothing = build(db, team="30")
    assert nothing["has_usable_group"] is False and nothing["groups"] == [] and nothing["tile_keys"] == []
    assert nothing["games_completed"] == 0 and nothing["windows"] == []
    # games exist but every possession count is missing: the ratings cannot be computed
    db.query(NbaTeamGame).filter(NbaTeamGame.team_id == "2").update({"poss_game": None})
    db.flush()
    blank = build(db, team="2")
    assert rows_of(blank)["team_off_rating"]["value"] is None
    assert rows_of(blank)["team_off_rating"]["status"] == "missing"
    assert "team_off_rating" not in blank["tile_keys"]
    assert next(t for t in blank["teams"] if t["id"] == "2")["usable"] is False


def test_bad_parameters_raise(pg_session):
    db = pg_session
    with pytest.raises(ValueError):
        build(db, window="l7")
    with pytest.raises(ValueError):
        build(db, st="XX")
    with pytest.raises(ValueError):
        build(db, season=1999)
    with pytest.raises(ValueError):
        build(db, season="2026; DROP TABLE games")


# ------------------------------------------------------------------ roster

def team_game_id(team, g, season=SEASON, season_type=2):
    """The game id seed_team_games gives team `team`'s game g (player rows must use the same id)."""
    return season * 100000 + season_type * 10000 + int(team) * 100 + g


def seed_player(db, espn, position, team="1", games=20, minutes=30.0, first_game=1, pts=20, fga=14, fta=5,
                late_pts=None, name=None):
    """A player with `games` games on `team`; game g is on day g. late_pts replaces pts from game 16."""
    player = add_player(db, espn, name=name or f"Player {espn}", position=position, team=team)
    for g in range(first_game, first_game + games):
        add_game(db, player, team_game_id(team, g), date=DAY0 + timedelta(days=g), minutes=minutes, team=team,
                 pts=late_pts if (late_pts is not None and g >= 16) else pts, fga=fga, fta=fta)
    db.flush()
    return player


def roster_of(groups):
    return {g["key"]: g for g in groups}


def test_roster_groups_order_rows_and_peer_average(pg_session):
    db = pg_session
    seed_team_games(db)
    seed_player(db, "11", "PG", pts=30)                       # best guard, 600 minutes
    seed_player(db, "12", "SG", pts=20, minutes=35.0)         # most minutes
    seed_player(db, "13", "G", pts=10, minutes=10.0)          # 200 minutes: below the floor, still listed
    seed_player(db, "21", "SF", pts=18)
    seed_player(db, "22", "PF", pts=22, minutes=32.0)
    seed_player(db, "31", "C", pts=24)
    seed_player(db, "41", "NA", pts=40)                       # position NA is excluded
    seed_player(db, "51", "PG", team="2", pts=14)             # a guard on another team: peer pool only
    groups = build_roster(db, "1", SEASON, "REG", "season")
    assert [g["key"] for g in groups] == ["guards", "forwards", "centers"]
    assert [g["label"] for g in groups] == ["Guards", "Forwards", "Centers"]
    by = roster_of(groups)
    assert [r["espn_id"] for r in by["guards"]["rows"]] == ["12", "11", "13"]  # minutes, descending
    assert [r["espn_id"] for r in by["forwards"]["rows"]] == ["22", "21"]
    assert [r["espn_id"] for r in by["centers"]["rows"]] == ["31"]
    assert all(r["espn_id"] != "41" for g in groups for r in g["rows"])
    top = by["guards"]["rows"][1]  # player 11
    assert top["name"] == "Player 11" and top["position"] == "PG" and top["format"] == "rate"
    assert top["value"] == pytest.approx(derive.ts_pct(30 * 20, 14 * 20, 5 * 20))
    assert top["n"] == 600 and top["n_unit"] == "minutes" and top["headshot"] is None
    assert top["headline_metric"] == "ts_pct" and top["source"] == "derived"
    # peer average: guards with 500+ minutes in the league (11, 12 and the other team's 51), not 13
    expected = sum(derive.ts_pct(p * 20, 14 * 20, 5 * 20) for p in (30, 20, 14)) / 3
    assert all(r["peer_avg"] == pytest.approx(expected) for r in by["guards"]["rows"])
    assert by["guards"]["source"] == "derived" and by["guards"]["floor"] == 500
    assert by["guards"]["source_text"] == f"Source: our calculation (v{derive.CALC_VERSION}) from ESPN box scores."
    assert by["centers"]["rows"][0]["peer_avg"] == pytest.approx(derive.ts_pct(24 * 20, 14 * 20, 5 * 20))


def test_roster_player_without_a_name_gets_a_placeholder_and_validates(pg_session):
    """WR-05: players.name is nullable; one NULL name must not break the response model."""
    from sqlalchemy import update

    from src.api.nba_schemas import RosterRow
    from src.models import Player

    db = pg_session
    seed_team_games(db)
    seed_player(db, "11", "PG", pts=30)
    seed_player(db, "12", "SG", pts=20)
    db.execute(update(Player).where(Player.espn_id == "12").values(name=None))
    db.flush()
    rows = roster_of(build_roster(db, "1", SEASON, "REG", "season"))["guards"]["rows"]
    unnamed = next(r for r in rows if r["espn_id"] == "12")
    assert unnamed["name"] == "Player 12"
    assert [RosterRow(**r).name for r in rows if r["espn_id"] == "12"] == ["Player 12"]


def test_roster_caps_each_group_at_25_rows(pg_session):
    db = pg_session
    seed_team_games(db)
    for i in range(30):
        seed_player(db, str(100 + i), "SG", games=2, minutes=10.0 + i)  # distinct minutes
    guards = roster_of(build_roster(db, "1", SEASON, "REG", "season"))["guards"]["rows"]
    assert len(guards) == 25
    assert [r["n"] for r in guards] == sorted((r["n"] for r in guards), reverse=True)
    assert guards[0]["n"] == 2 * 39  # the 25 players with the most minutes were kept
    assert guards[-1]["n"] == 2 * 15


def test_roster_window_uses_the_teams_last_n_games(pg_session):
    db = pg_session
    seed_team_games(db)  # team 1 played games 1..24 on days 1..24
    seed_player(db, "11", "PG", games=24, pts=10, late_pts=30)  # 30 points from game 16 on
    seed_player(db, "12", "PG", games=10)                       # played games 1-10 only
    seed_player(db, "13", "PG", games=5, first_game=20)         # played games 20-24
    l5 = roster_of(build_roster(db, "1", SEASON, "REG", "l5"))["guards"]["rows"]
    assert {r["espn_id"] for r in l5} == {"11", "13"}  # 12 played none of the team's last five games
    rows = {r["espn_id"]: r for r in l5}
    assert rows["11"]["n"] == 5 * 30 and rows["11"]["value"] == pytest.approx(derive.ts_pct(30 * 5, 14 * 5, 5 * 5))
    assert rows["13"]["n"] == 5 * 30
    l10 = {r["espn_id"] for r in roster_of(build_roster(db, "1", SEASON, "REG", "l10"))["guards"]["rows"]}
    assert l10 == {"11", "13"}  # games 15-24
    season = {r["espn_id"]: r for r in roster_of(build_roster(db, "1", SEASON, "REG", "season"))["guards"]["rows"]}
    assert set(season) == {"11", "12", "13"} and season["11"]["n"] == 24 * 30


def test_roster_counts_only_minutes_with_this_team(pg_session):
    db = pg_session
    seed_team_games(db)
    traded = seed_player(db, "11", "SG", team="1", games=10)
    for g in range(11, 21):  # the rest of the season on team 2
        add_game(db, traded, team_game_id("2", g), date=DAY0 + timedelta(days=g), minutes=30.0, team="2")
    db.flush()
    row = roster_of(build_roster(db, "1", SEASON, "REG", "season"))["guards"]["rows"][0]
    assert row["espn_id"] == "11" and row["n"] == 300


def test_roster_player_with_no_shot_attempts_has_no_value(pg_session):
    db = pg_session
    seed_team_games(db)
    seed_player(db, "11", "C", pts=0, fga=0, fta=0)
    row = roster_of(build_roster(db, "1", SEASON, "REG", "season"))["centers"]["rows"][0]
    assert row["value"] is None and row["n"] == 600 and row["espn_id"] == "11"
    assert row["peer_avg"] is None  # no center has a usable TS%


def test_roster_unknown_team_and_empty_team(pg_session):
    db = pg_session
    seed_team_games(db)
    assert build_roster(db, "38", SEASON, "REG", "season") == []
    groups = build_roster(db, "1", SEASON, "REG", "season")
    assert [g["rows"] for g in groups] == [[], [], []]
    with pytest.raises(ValueError):
        build_roster(db, "1", SEASON, "REG", "l7")


def test_team_page_carries_the_roster_without_restricted_sources(pg_session):
    db = pg_session
    seed_team_games(db)
    seed_player(db, "11", "PG", games=24)
    seed_player(db, "31", "C", pts=24, games=24)
    put_value(db, "ts_pct", "sportradar", "11", 0.987, 900)
    payload = build(db, team="1")
    guards = roster_of(payload["roster"])["guards"]["rows"]
    assert [r["espn_id"] for r in guards] == ["11"]
    assert guards[0]["value"] == pytest.approx(derive.ts_pct(20 * 24, 14 * 24, 5 * 24))
    text = json.dumps(payload, default=str)
    assert "sportradar" not in text and "0.987" not in text
    # the roster follows the window the page is on
    assert roster_of(build(db, team="1", window="l5")["roster"])["guards"]["rows"][0]["n"] == 5 * 30
