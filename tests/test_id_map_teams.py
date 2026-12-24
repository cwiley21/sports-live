"""Phase 31 team identity: reviewed tables, no abbreviation comparison, no link seeding."""
from datetime import datetime

from sqlalchemy import func, select

from src.linking.matcher import match_game
from src.linking.records import ProviderRecord
from src.linking.team_table import espn_team_id_for
from src.models import Game, ProviderIdLink

KICK = datetime(2098, 9, 14, 17, 0)


def test_la_was_alias_same_ids():
    assert espn_team_id_for("nfl", "LA") == espn_team_id_for("nfl", "LAR") == "14"
    assert espn_team_id_for("nfl", "WAS") == espn_team_id_for("nfl", "WSH") == "28"


def test_historical_codes_resolve():
    assert [espn_team_id_for("nfl", c) for c in ("SD", "OAK", "STL")] == ["24", "13", "14"]


def test_unknown_code_is_none():
    assert espn_team_id_for("nfl", "ZZZ") is None
    assert espn_team_id_for("nfl", None) is None
    assert espn_team_id_for("mlb", "NYY") is None
    assert espn_team_id_for("nba", "nope") is None


def test_nba_resolves_through_nba_team():
    assert espn_team_id_for("nba", "1610612738") == "2"


def _rec(home, away):
    return ProviderRecord("fake_fallback", "nfl", "game", "FB-T", extra={
        "season": 2098, "season_type": "REG", "week": 1, "kickoff_utc": KICK.isoformat(),
        "home_team_key": home, "away_team_key": away})


def test_fallback_team_resolves_without_link_seeding(lab_db):
    lab_db.add(Game(espn_id="T1", sport="nfl", season=2098, season_type=2, week=1, game_date=KICK,
                    home_team_id="14", home_team_abbr="LAR", away_team_id="28", away_team_abbr="WSH"))
    lab_db.flush()
    n = lab_db.scalar(select(func.count()).select_from(ProviderIdLink).where(
        ProviderIdLink.provider == "fake_fallback", ProviderIdLink.entity_type == "team"))
    assert n == 0
    out = match_game(lab_db, _rec("LA", "WAS"))
    assert (out.kind, out.internal_key) == ("auto", "espn:T1")


def test_unknown_code_quarantines(lab_db):
    out = match_game(lab_db, _rec("LA", "QQQ"))
    assert (out.kind, out.reason) == ("quarantine", "no_team_link")


def test_abbreviation_equal_but_ids_differ_does_not_match(lab_db):
    # Game row abbreviations say LAR/WSH but its team ids are different teams
    lab_db.add(Game(espn_id="T2", sport="nfl", season=2098, season_type=2, week=1, game_date=KICK,
                    home_team_id="1", home_team_abbr="LAR", away_team_id="2", away_team_abbr="WSH"))
    lab_db.flush()
    out = match_game(lab_db, _rec("LAR", "WSH"))
    assert (out.kind, out.reason) == ("quarantine", "no_schedule_match")
