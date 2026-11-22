"""stats.nba.com identity linking: crosswalk teams, exact-profile players, quarantine and its cap."""
import json
from datetime import date, datetime

import pytest
from sqlalchemy import select

from src.ingest.parse_util import fold_name
from src.models import Player, ProviderIdLink, ProviderLinkEvent
from src.nba_analytics import identity, teams
from src.providers.sportradar.teams import NBA_TEAMS
from tests._admin_helpers import make_engine_session

NOW = datetime(2026, 11, 17, 12, 0, 0)
# NBA.com TEAM_ID of the Miami Heat (ESPN id 14, abbr MIA) and the Boston Celtics (ESPN id 2, BOS).
MIA_NBA = "1610612748"
BOS_NBA = "1610612738"


def _app(espn_id, name, birth, pos="PG", team="14", abbr="MIA"):
    return Player(espn_id=espn_id, sport="nba", name=name, search_name=fold_name(name),
                  position_abbr=pos, birth_date=birth, current_team_id=team, current_team_abbr=abbr)


@pytest.fixture
def db():
    engine, factory = make_engine_session()
    s = factory()
    # one placeholder player per current team so the team matcher knows all 30 ESPN team ids
    for info in teams.TEAM_INFO.values():
        s.add(_app(f"T{info.id}", f"Placeholder {info.abbr}", None, pos="NA", team=info.id, abbr=info.abbr))
    s.add_all([
        _app("A1", "Fixture Player One", date(1999, 2, 28), pos="PG"),
        _app("A2", "Fixture Player Two", date(1997, 7, 4), pos="C"),
        _app("A3", "Fixture Player Three", date(2000, 1, 1), pos="SF"),
        _app("A4", "Fixture Player Four", None, pos="SG"),
    ])
    s.commit()
    yield s
    s.close()


def _link(db, key, entity="player"):
    return db.execute(select(ProviderIdLink).where(
        ProviderIdLink.provider == "nba_stats", ProviderIdLink.entity_type == entity,
        ProviderIdLink.provider_key == key)).scalar_one_or_none()


def _reasons(db, link):
    events = db.execute(select(ProviderLinkEvent).where(
        ProviderLinkEvent.link_id == link.id, ProviderLinkEvent.event == "quarantined")).scalars()
    return [json.loads(e.detail_json).get("reason") for e in events]


# ------------------------------------------------------------------ teams

def test_teams(db):
    report = identity.IdentityReport()
    for nba_id, team in NBA_TEAMS.items():
        key = identity.link_team(db, nba_id, team.display_name, team.nba_abbr, report, NOW)
        assert key == f"espn:{team.espn_id}"
        link = _link(db, nba_id, "team")
        assert link.status == "auto" and link.match_rule == "crosswalk_id"
    assert len(NBA_TEAMS) == 30
    assert report.counts["team"]["created"] == 30 and report.counts["team"]["auto"] == 30

    # relinking is idempotent
    again = identity.IdentityReport()
    assert identity.link_team(db, MIA_NBA, "Miami Heat", None, again, NOW) == "espn:14"
    assert again.counts["team"]["unchanged"] == 1 and again.counts["team"]["created"] == 0
    assert db.query(ProviderIdLink).filter_by(provider="nba_stats", entity_type="team").count() == 30


def test_unknown_team_raises_and_writes_nothing(db):
    with pytest.raises(teams.UnknownTeamCode):
        identity.link_team(db, "1610612999", "All-Stars", "ASG", identity.IdentityReport(), NOW)
    assert _link(db, "1610612999", "team") is None


# ------------------------------------------------------------------ position, birth date

@pytest.mark.parametrize("raw,want", [
    ("Guard", "G"), ("Forward", "F"), ("Center", "C"), ("Guard-Forward", "G"),
    ("Forward-Center", "F"), ("Center-Forward", "C"), ("Forward-Guard", "F"),
    ("", None), (None, None), ("Wing", None)])
def test_map_stats_position(raw, want):
    assert identity.map_stats_position(raw) == want


@pytest.mark.parametrize("raw,want", [
    ("PG", "G"), ("SG", "G"), ("G", "G"), ("SF", "F"), ("PF", "F"), ("F", "F"), ("C", "C"),
    ("NA", None), (None, None), ("", None)])
def test_map_espn_position(raw, want):
    assert identity.map_espn_position(raw) == want


@pytest.mark.parametrize("raw,want", [
    ("1998-03-12T00:00:00", date(1998, 3, 12)), ("1998-03-12", date(1998, 3, 12)),
    ("", None), ("   ", None), (None, None), ("March 12 1998", None),
    ("1998-13-45", None), ("1998-3-12", None), ("0001-01-01", None)])
def test_parse_birthdate(raw, want):
    assert identity.parse_birthdate(raw) == want


# ------------------------------------------------------------------ players

def _player(db, pid, name, birth, pos, team=MIA_NBA, report=None):
    report = report or identity.IdentityReport()
    return identity.link_player(db, pid, name, birth, pos, team, report, NOW), report


def test_players(db):
    # exact profile: name + birth date + position group (Guard ~ ESPN PG) + team -> auto link
    key, report = _player(db, "900001", "Fixture Player One", "1999-02-28T00:00:00", "Guard")
    assert key == "espn:A1"
    assert _link(db, "900001").status == "auto" and _link(db, "900001").match_rule == "exact_profile"
    assert report.counts["player"]["auto"] == 1

    # center, plain date text
    assert _player(db, "900002", "Fixture Player Two", "1997-07-04", "Center")[0] == "espn:A2"

    # same name, different birth date: never links
    key, _ = _player(db, "900003", "Fixture Player Three", "2001-05-05", "Forward")
    assert key is None
    assert _link(db, "900003").status == "quarantined" and _link(db, "900003").internal_key is None

    # position group differs (Guard vs ESPN SF): never links
    key, _ = _player(db, "900005", "Fixture Player Three", "2000-01-01", "Guard")
    assert key is None and _link(db, "900005").status == "quarantined"

    # team differs (Boston vs ESPN MIA): filtered out as implausible, no row at all
    key, report = _player(db, "900006", "Fixture Player Three", "2000-01-01", "Forward", team=BOS_NBA)
    assert key is None and _link(db, "900006") is None
    assert report.counts["player"]["no_candidate"] == 1

    # not in ESPN at all: no_candidate, no row
    key, report = _player(db, "900007", "Nobody Atall", "1990-01-01", "Guard")
    assert key is None and _link(db, "900007") is None
    assert report.counts["player"]["no_candidate"] == 1

    # relinking is idempotent
    key, report = _player(db, "900001", "Fixture Player One", "1999-02-28T00:00:00", "Guard")
    assert key == "espn:A1" and report.counts["player"]["unchanged"] == 1


def test_missing_birth_date_quarantines_never_links(db):
    # ESPN also has no birth date for A4: both sides null must still not match
    for raw in (None, "", "garbage"):
        key, _ = _player(db, "900010", "Fixture Player Four", raw, "Guard")
        assert key is None
    link = _link(db, "900010")
    assert link.status == "quarantined" and link.internal_key is None
    assert _reasons(db, link) == ["insufficient_profile"]
    # ESPN has a birth date but the record does not: name alone is never enough
    key, _ = _player(db, "900011", "Fixture Player One", None, "Guard")
    assert key is None and _link(db, "900011").status == "quarantined"
    assert db.query(ProviderIdLink).filter_by(provider="nba_stats", internal_key="espn:A1").count() == 0


def test_unknown_or_missing_team_never_links(db):
    for pid, team in (("900020", "0"), ("900021", None)):
        key, _ = _player(db, pid, "Fixture Player One", "1999-02-28", "Guard", team=team)
        # no team evidence: the name filter has no team to compare, record reaches the linker incomplete
        assert key is None
        assert _link(db, pid).status == "quarantined"


def test_linked_team_row_is_used_for_team_equality(db):
    identity.link_team(db, MIA_NBA, "Miami Heat", None, identity.IdentityReport(), NOW)
    assert _player(db, "900030", "Fixture Player One", "1999-02-28", "Guard")[0] == "espn:A1"


def test_plausible_candidates(db):
    names = lambda rows: sorted(p.espn_id for p in rows)  # noqa: E731
    assert names(identity.plausible_candidates(db, "Fixture Player One", "MIA")) == ["A1"]
    # case and accent folding
    assert names(identity.plausible_candidates(db, "FIXTURE  player one", "mia")) == ["A1"]
    # wrong team, unknown name, blank name
    assert identity.plausible_candidates(db, "Fixture Player One", "BOS") == []
    assert identity.plausible_candidates(db, "Somebody Else", "MIA") == []
    assert identity.plausible_candidates(db, "", "MIA") == []
    assert identity.plausible_candidates(db, None, None) == []
    # no team given: name alone keeps it plausible (only a pre-filter, never a link)
    assert names(identity.plausible_candidates(db, "Fixture Player One", None)) == ["A1"]


def test_quarantine_cap_defers_the_51st(db):
    for i in range(55):
        db.add(_app(f"Q{i}", f"Capped Person {i}", date(1990, 1, 1), pos="PG"))
    db.commit()
    report = identity.IdentityReport()
    for i in range(55):
        # wrong birth date: each one quarantines
        identity.link_player(db, f"8{i:05d}", f"Capped Person {i}", "1991-01-01", "Guard", MIA_NBA,
                             report, NOW)
    p = report.counts["player"]
    assert p["quarantined"] == identity.MAX_QUARANTINE_PER_RUN == 50
    assert p["created"] == 50 and p["deferred"] == 5
    assert db.query(ProviderIdLink).filter(
        ProviderIdLink.provider == "nba_stats", ProviderIdLink.entity_type == "player").count() == 50
    assert _link(db, "800050") is None  # the 51st got no row

    # a new run (fresh report) picks up the deferred ones
    nxt = identity.IdentityReport()
    identity.link_player(db, "800050", "Capped Person 50", "1991-01-01", "Guard", MIA_NBA, nxt, NOW)
    assert _link(db, "800050").status == "quarantined"


def test_cap_does_not_defer_auto_links(db):
    report = identity.IdentityReport()
    report.quarantine_created = identity.MAX_QUARANTINE_PER_RUN
    assert identity.link_player(db, "900040", "Fixture Player One", "1999-02-28", "Guard", MIA_NBA,
                                report, NOW) == "espn:A1"
    assert report.counts["player"]["deferred"] == 0


def test_report_merge_and_dict():
    a, b = identity.IdentityReport(), identity.IdentityReport()
    a.bump("player", "auto")
    b.bump("player", "auto")
    b.bump("team", "created")
    b.quarantine_created = 3
    a.merge(b)
    assert a.to_dict()["player"]["auto"] == 2 and a.to_dict()["team"]["created"] == 1
    assert a.quarantine_created == 3
