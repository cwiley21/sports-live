"""Phase 31 schedule-based game matching with a fake fallback provider (no seeded team links)."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from src.linking.matcher import match_game
from src.linking.records import ProviderRecord
from src.linking.schedule import normalise_season_type
from src.models import Game, NflverseGame, ProviderIdLink

KICK = datetime(2099, 9, 14, 17, 0)  # naive UTC
LAR, SEA = "14", "26"


def _game(espn, home="LAR", away="SEA", hid=LAR, aid=SEA, when=KICK, week=1, stype=2, season=2099):
    return Game(espn_id=espn, sport="nfl", season=season, season_type=stype, week=week, game_date=when,
                home_team_id=hid, home_team_abbr=home, away_team_id=aid, away_team_abbr=away)


def _rec(home="LAR", away="SEA", when=KICK, week=1, stype="REG", season=2099, key="FB-1"):
    return ProviderRecord("fake_fallback", "nfl", "game", key, extra={
        "season": season, "season_type": stype, "week": week, "kickoff_utc": when.isoformat(),
        "home_team_key": home, "away_team_key": away})


def test_schedule_single_candidate_auto(lab_db):
    lab_db.add(_game("S1")); lab_db.flush()
    out = match_game(lab_db, _rec())
    assert (out.kind, out.rule, out.internal_key) == ("auto", "schedule", "espn:S1")


def test_decided_team_link_wins_over_table(lab_db):
    # decided link maps fallback key "XX1"->SEA(26), "XX2"->LAR(14); the table knows neither
    for k, v in (("XX1", "espn:14"), ("XX2", "espn:26")):
        lab_db.add(ProviderIdLink(provider="fake_fallback", sport="nfl", entity_type="team",
                                  provider_key=k, internal_key=v, status="confirmed", match_rule="crosswalk_id"))
    lab_db.add(_game("S1")); lab_db.flush()
    assert match_game(lab_db, _rec(home="XX1", away="XX2")).internal_key == "espn:S1"


def test_neutral_site_unordered_pair(lab_db):
    lab_db.add(_game("S1")); lab_db.flush()
    out = match_game(lab_db, _rec(home="SEA", away="LAR"))
    assert (out.kind, out.internal_key) == ("auto", "espn:S1")


def test_kickoff_window_plus_minus_one_day(lab_db):
    lab_db.add(_game("S1")); lab_db.flush()
    assert match_game(lab_db, _rec(when=KICK + timedelta(hours=23))).kind == "auto"
    out = match_game(lab_db, _rec(when=KICK + timedelta(days=2)))
    assert (out.kind, out.reason) == ("quarantine", "no_schedule_match")


def test_ambiguous_quarantines(lab_db):
    lab_db.add_all([_game("S1"), _game("S2")]); lab_db.flush()
    out = match_game(lab_db, _rec())
    assert (out.kind, out.reason) == ("quarantine", "ambiguous_schedule_match")
    assert {c.internal_key for c in out.candidates} == {"espn:S1", "espn:S2"}


def test_unknown_team_key_quarantines(lab_db):
    lab_db.add(_game("S1")); lab_db.flush()
    out = match_game(lab_db, _rec(home="ZZZ"))
    assert (out.kind, out.reason, out.internal_key) == ("quarantine", "no_team_link", None)


def test_outage_game_from_nflverse_only(lab_db):
    lab_db.add(NflverseGame(game_id="2099_01_SEA_LA", season=2099, season_type="REG", week=1,
                            home_team="LA", away_team="SEA", espn="N1",
                            kickoff_utc=KICK.replace(tzinfo=timezone.utc)))
    lab_db.flush()
    assert lab_db.scalar(select(func.count()).select_from(Game).where(Game.season == 2099)) == 0
    out = match_game(lab_db, _rec())
    assert (out.kind, out.rule, out.internal_key) == ("auto", "schedule", "espn:N1")


def test_duplicate_espn_in_season_not_linked(lab_db):
    for gid, wk in (("2099_01_SEA_LA", 1), ("2099_02_SEA_LA", 2)):
        lab_db.add(NflverseGame(game_id=gid, season=2099, season_type="REG", week=wk,
                                home_team="LA", away_team="SEA", espn="DUP",
                                kickoff_utc=(KICK + timedelta(days=7 * (wk - 1))).replace(tzinfo=timezone.utc)))
    lab_db.flush()
    out = match_game(lab_db, _rec())
    assert out.kind == "quarantine" and out.internal_key is None


def test_season_type_normalisation():
    assert [normalise_season_type(v) for v in (2, 3, 1, "REG", "POST")] == ["REG", "POST", None, "REG", "POST"]
    assert [normalise_season_type(v) for v in ("2", " 3 ", "1", "reg")] == ["REG", "POST", None, "REG"]


def test_never_creates_game_row(lab_db):
    before = lab_db.scalar(select(func.count()).select_from(Game))
    match_game(lab_db, _rec(key="A"))
    match_game(lab_db, _rec(home="ZZZ", key="B"))
    assert lab_db.scalar(select(func.count()).select_from(Game)) == before


def test_no_schedule_match_offers_review_candidates_without_auto_link(lab_db):
    """WR-03: a near miss (wrong week here) quarantines with a confirmable candidate."""
    lab_db.add(_game("S1")); lab_db.flush()
    out = match_game(lab_db, _rec(week=2))
    assert (out.kind, out.reason, out.internal_key) == ("quarantine", "no_schedule_match", None)
    assert [c.internal_key for c in out.candidates] == ["espn:S1"]
    assert out.candidates[0].matched_on == ["team", "kickoff_window"]  # WR-02: no "schedule" claim


def test_no_team_link_offers_review_candidates_sharing_a_team(lab_db):
    """WR-03: one unresolved team still yields candidates sharing the resolved team."""
    lab_db.add_all([_game("S1"), _game("S9", home="KC", away="DEN", hid="12", aid="7")]); lab_db.flush()
    out = match_game(lab_db, _rec(home="ZZZ"))
    assert (out.kind, out.reason, out.internal_key) == ("quarantine", "no_team_link", None)
    assert [c.internal_key for c in out.candidates] == ["espn:S1"]
    assert out.candidates[0].matched_on == ["team", "kickoff_window"]


def test_review_candidates_without_a_shared_team_claim_only_the_kickoff_window(lab_db):
    """WR-02 (iteration 2): with neither team resolved, a window candidate shares no team, so its
    evidence must not say "team" or "schedule"."""
    lab_db.add(_game("S1")); lab_db.flush()
    out = match_game(lab_db, _rec(home="ZZZ", away="YYY"))
    assert (out.kind, out.reason, out.internal_key) == ("quarantine", "no_team_link", None)
    assert [c.internal_key for c in out.candidates] == ["espn:S1"]
    assert out.candidates[0].matched_on == ["kickoff_window"]
