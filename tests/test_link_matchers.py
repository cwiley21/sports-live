"""D-01 matchers: crosswalk or exact profile auto-match, everything else quarantines, no writes."""
import json
import re
from datetime import date, datetime
from pathlib import Path

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.orm import sessionmaker

from src.ingest.parse_util import fold_name
from src.linking import matcher
from src.linking.matcher import MATCHERS, match_game, match_player, match_team, team_as_of
from src.linking.records import ProviderRecord
from src.models import Game, Player, PlayerGameStat, ProviderIdLink
from tests._pgdb import pg_engine

FIX = Path(__file__).parent / "fixtures" / "providers"
SEED = json.loads((FIX / "espn_seed.json").read_text(encoding="utf-8"))
B = json.loads((FIX / "fixture_b.json").read_text(encoding="utf-8"))


def _d(value):
    return date.fromisoformat(value) if value else None


@pytest.fixture
def db():
    engine = pg_engine()
    s = sessionmaker(bind=engine, expire_on_commit=False)()
    for p in SEED["players"]:
        s.add(Player(espn_id=p["espn_id"], sport=p["sport"], name=p["name"], search_name=fold_name(p["name"]),
                     position_abbr=p["position_abbr"], birth_date=_d(p["birth_date"]),
                     current_team_abbr=p["current_team_abbr"], current_team_id=p["current_team_id"]))
    for g in SEED["games"]:
        s.add(Game(espn_id=g["espn_id"], sport=g["sport"], season=g["season"],
                   game_date=datetime.fromisoformat(g["game_date"]), home_team_id=g["home_team_id"],
                   home_team_abbr=g["home_team_abbr"], away_team_id=g["away_team_id"],
                   away_team_abbr=g["away_team_abbr"], home_score=g["home_score"],
                   away_score=g["away_score"], state=g["state"], completed=g["completed"]))
    s.commit()
    for st in SEED["player_game_stats_team"]:
        p = s.scalar(select(Player).where(Player.espn_id == st["espn_id"]))
        g = s.scalar(select(Game).where(Game.espn_id == st["game_espn_id"]))
        s.add(PlayerGameStat(player_id=p.id, game_id=g.id, sport=g.sport, team_abbr=st["team_abbr"],
                             game_date=g.game_date))
    s.commit()
    yield s
    s.close()


def rec(d, sport, entity="player", provider="fixture_b"):
    return ProviderRecord(
        provider=provider, sport=sport, entity_type=entity, provider_key=d["provider_key"],
        name=d.get("name"), team_abbr=d.get("team_abbr"), position=d.get("position"),
        birth_date=_d(d.get("birth_date")), crosswalk=dict(d.get("crosswalk") or {}),
        as_of_date=_d(d.get("as_of_date")),
        extra={k: d[k] for k in ("home_team_abbr", "away_team_abbr", "game_date") if k in d},
    )


def case(group, c, idx=0):
    return [r for r in B[group] if r["case"] == c][idx]


def link(db, key, internal, status="auto", sport="nfl", entity="player"):
    db.add(ProviderIdLink(provider="fixture_b", sport=sport, entity_type=entity, provider_key=key,
                          internal_key=internal, status=status, match_rule="crosswalk_id"))
    db.commit()


def test_crosswalk_id_autolinks(db):
    out = match_player(db, rec(case("players", "a"), "nfl"))
    assert (out.kind, out.rule, out.internal_key) == ("auto", "crosswalk_id", "espn:P1")
    unknown = ProviderRecord("fixture_b", "nfl", "player", "B-x", crosswalk={"espn": "NOPE"})
    out = match_player(db, unknown)
    assert (out.kind, out.reason) == ("quarantine", "crosswalk_unknown")


def test_exact_profile_requires_all_fields(db):
    out = match_player(db, rec(case("players", "b"), "nba"))
    assert (out.kind, out.rule, out.internal_key) == ("auto", "exact_profile", "espn:N1")
    base = rec(case("players", "b"), "nba")
    for field in ("name", "team_abbr", "position", "birth_date"):
        kwargs = {**base.__dict__, field: None}
        out = match_player(db, ProviderRecord(**kwargs))
        assert out.kind == "quarantine", field
    wrong_pos = ProviderRecord(**{**base.__dict__, "position": "C"})
    assert match_player(db, wrong_pos).kind == "quarantine"
    # folded name equality (case and accents) still matches
    folded = ProviderRecord(**{**base.__dict__, "name": "HOOP  Fixturé".replace("  ", " ")})
    assert match_player(db, folded).internal_key == "espn:N1"


def test_null_never_equals(db):
    out = match_player(db, rec(case("players", "i"), "nfl"))
    assert out.kind == "quarantine" and out.reason == "insufficient_profile"
    # even with a birthdate on the record, the candidate (P4) has a NULL birthdate
    full = ProviderRecord(**{**rec(case("players", "i"), "nfl").__dict__, "birth_date": date(1996, 1, 1)})
    out = match_player(db, full)
    assert out.kind == "quarantine"


def test_ambiguous_and_unmatched_quarantine(db):
    dupe = match_player(db, rec(case("players", "c"), "nfl"))
    assert dupe.kind == "quarantine" and dupe.reason == "ambiguous_exact_profile"
    assert [c.internal_key for c in dupe.candidates] == ["espn:P2", "espn:P3"]
    assert set(dupe.candidates[0].matched_on) == {"name", "team", "birth_date", "position"}
    nobody = match_player(db, rec(case("players", "d"), "nfl"))
    assert (nobody.kind, nobody.reason, nobody.candidates) == ("quarantine", "no_match", [])


def test_crosswalk_disagrees_with_profile_quarantines(db):
    base = rec(case("players", "a"), "nfl")  # profile of P1
    disagree = ProviderRecord(**{**base.__dict__, "crosswalk": {"espn": "P2"}})
    out = match_player(db, disagree)
    assert (out.kind, out.reason) == ("quarantine", "evidence_disagrees")


def test_two_keys_one_internal_quarantined(db):
    link(db, "B-100", "espn:P1")
    out = match_player(db, rec(case("players", "j"), "nfl"))
    assert (out.kind, out.reason) == ("quarantine", "internal_already_linked")
    # the same provider key re-matching its own target is fine
    assert match_player(db, rec(case("players", "a"), "nfl")).kind == "auto"
    # a quarantined or rejected link does not occupy the target
    db.query(ProviderIdLink).delete()
    link(db, "B-100", "espn:P1", status="rejected")
    assert match_player(db, rec(case("players", "j"), "nfl")).kind == "auto"


def test_team_only_by_crosswalk(db):
    auto = match_team(db, rec(case("teams", "k", 0), "nfl", "team"))
    assert (auto.kind, auto.rule, auto.internal_key) == ("auto", "crosswalk_id", "espn:101")
    unknown = match_team(db, rec(case("teams", "k", 1), "nfl", "team"))
    assert (unknown.kind, unknown.candidates) == ("quarantine", [])
    # no crosswalk: matching abbreviation yields a candidate but never an auto link
    no_xw = ProviderRecord("fixture_b", "nfl", "team", "BT-9", team_abbr="aaa")
    out = match_team(db, no_xw)
    assert out.kind == "quarantine"
    assert [c.internal_key for c in out.candidates] == ["espn:101"]
    # crosswalk to an id unknown for this sport quarantines
    wrong_sport = ProviderRecord("fixture_b", "nba", "team", "BT-1", crosswalk={"espn": "999"})
    assert match_team(db, wrong_sport).kind == "quarantine"


def test_game_only_by_crosswalk_and_never_created(db):
    before = db.scalar(select(func.count()).select_from(Game))
    g = case("games", "g")
    auto = match_game(db, rec(g, "nfl", "game"))
    assert (auto.kind, auto.internal_key) == ("auto", "espn:G1")
    wrong_sport = match_game(db, rec(g, "nba", "game"))
    assert wrong_sport.kind == "quarantine"
    provider_only = match_game(db, rec(case("games", "h"), "nfl", "game"))
    assert (provider_only.kind, provider_only.candidates) == ("quarantine", [])
    # no crosswalk and no schedule fields: quarantine, nothing guessed from abbreviations
    same_day = ProviderRecord("fixture_b", "nfl", "game", "B-G7", team_abbr="AAA", as_of_date=date(2025, 9, 7))
    out = match_game(db, same_day)
    assert out.kind == "quarantine" and out.internal_key is None
    # schedule contract: team keys resolve by ESPN team id; no such game exists -> no guess
    sched = ProviderRecord("fixture_b", "nfl", "game", "B-G8", extra={
        "season": 2025, "season_type": "REG", "week": 1, "kickoff_utc": "2025-09-07T17:00:00",
        "home_team_key": "AAA", "away_team_key": "ZZZ"})
    out = match_game(db, sched)
    assert (out.kind, out.reason, out.internal_key) == ("quarantine", "no_team_link", None)
    assert db.scalar(select(func.count()).select_from(Game)) == before


def test_candidates_exact_equality_top3(db):
    for i, (name, bd, team) in enumerate([
        ("Alex Fixture", date(1990, 1, 1), "ZZZ"),   # name only
        ("Other Person", date(1995, 3, 4), "ZZZ"),   # birth_date only
        ("Third Person", date(1980, 1, 1), "AAA"),   # team only
        ("Fourth Person", date(1981, 1, 1), "AAA"),  # team only, later id
    ]):
        db.add(Player(espn_id=f"X{i}", sport="nfl", name=name, search_name=fold_name(name),
                      birth_date=bd, current_team_abbr=team, position_abbr="TE"))
    db.commit()
    out = match_player(db, ProviderRecord("fixture_b", "nfl", "player", "B-77", name="Alex Fixture",
                                          team_abbr="AAA", position="QB", birth_date=date(1995, 3, 4)))
    # P1 is a full exact match so it auto-links; ask for candidates directly
    assert out.kind == "auto"
    cands = matcher.generate_player_candidates(db, ProviderRecord(
        "fixture_b", "nfl", "player", "B-78", name="Alex Fixture", team_abbr="AAA", position="QB",
        birth_date=date(1995, 3, 4)))
    assert len(cands) == 3
    assert cands[0].internal_key == "espn:P1" and len(cands[0].matched_on) == 4
    counts = [len(c.matched_on) for c in cands]
    assert counts == sorted(counts, reverse=True)
    allowed = {"name", "team", "birth_date", "position", "crosswalk_id"}
    assert all(set(c.matched_on) <= allowed for c in cands)
    assert cands[0].ids == [{"label": "ESPN ID", "value": "P1"}]
    # no candidate shares nothing with the record
    assert all(c.matched_on for c in cands)
    # team (or position) alone never makes a candidate: identity evidence is required
    assert all({"name", "birth_date", "crosswalk_id"} & set(c.matched_on) for c in cands)
    assert not {"espn:X2", "espn:X3"} & {c.internal_key for c in cands}


def test_sport_scoping(db):
    # N2 is an NBA player with the same name/team/position/birthdate as nfl P1
    out = match_player(db, rec(case("players", "a"), "nfl", "player"))
    assert out.internal_key == "espn:P1"
    cands = matcher.generate_player_candidates(db, ProviderRecord(
        "fixture_b", "nfl", "player", "B-80", name="Alex Fixture", team_abbr="AAA",
        position="QB", birth_date=date(1995, 3, 4)))
    assert [c.internal_key for c in cands] == ["espn:P1", "espn:P4"][: len(cands)]
    assert "espn:N2" not in {c.internal_key for c in cands}
    exact_nba = ProviderRecord("fixture_b", "nba", "player", "B-81", name="Alex Fixture", team_abbr="AAA",
                               position="QB", birth_date=date(1995, 3, 4))
    assert match_player(db, exact_nba).internal_key == "espn:N2"


def test_team_as_of_uses_dated_stat_line(db):
    p1 = db.scalar(select(Player).where(Player.espn_id == "P1"))
    assert team_as_of(db, p1, None) == "AAA"
    assert team_as_of(db, p1, date(2025, 9, 6)) is None  # before any stat line
    assert team_as_of(db, p1, date(2025, 9, 8)) == "AAA"
    # a later transfer: the dated stat line wins over the current team
    g3 = Game(espn_id="G3", sport="nfl", game_date=datetime(2025, 10, 5), home_team_abbr="EEE", away_team_abbr="AAA")
    db.add(g3)
    db.flush()
    db.add(PlayerGameStat(player_id=p1.id, game_id=g3.id, sport="nfl", team_abbr="EEE"))
    db.commit()
    assert team_as_of(db, p1, date(2025, 10, 6)) == "EEE"
    assert team_as_of(db, p1, date(2025, 9, 8)) == "AAA"
    base = rec(case("players", "b"), "nfl")
    on_aaa = ProviderRecord(**{**base.__dict__, "name": "Alex Fixture", "position": "QB",
                               "birth_date": date(1995, 3, 4), "team_abbr": "EEE", "as_of_date": date(2025, 10, 6)})
    assert match_player(db, on_aaa).internal_key == "espn:P1"
    on_old = ProviderRecord(**{**on_aaa.__dict__, "as_of_date": date(2025, 9, 8)})
    assert match_player(db, on_old).kind == "quarantine"  # EEE was not his team on that date


def test_resolved_team_link_compares_ids(db):
    link(db, "BT-1", "espn:101", sport="nfl", entity="team")
    r = ProviderRecord("fixture_b", "nfl", "player", "B-90", name="Alex Fixture", team_key="BT-1",
                       position="QB", birth_date=date(1995, 3, 4))
    assert match_player(db, r).internal_key == "espn:P1"
    link(db, "BT-2", "espn:102", sport="nfl", entity="team")
    other = ProviderRecord(**{**r.__dict__, "team_key": "BT-2"})
    assert match_player(db, other).kind == "quarantine"


def test_matchers_registry_and_no_writes(db):
    assert set(MATCHERS) == {"player", "team", "game"}
    statements = []

    @event.listens_for(db.get_bind(), "before_cursor_execute")
    def capture(conn, cursor, statement, *a):
        statements.append(statement.lstrip().upper())

    try:
        MATCHERS["player"](db, rec(case("players", "c"), "nfl"))
        MATCHERS["team"](db, rec(case("teams", "k", 0), "nfl", "team"))
        MATCHERS["game"](db, rec(case("games", "g"), "nfl", "game"))
        assert statements and all(s.startswith("SELECT") for s in statements)
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", capture)


def test_matcher_is_select_only():
    source = (Path(matcher.__file__)).read_text(encoding="utf-8")
    assert not re.search(r"\.add\(|\.update\(|\.delete\(|insert\(|\.merge\(|\.commit\(|\.flush\(", source)


def test_no_fuzzy_imports():
    for path in Path(matcher.__file__).parent.glob("*.py"):
        source = path.read_text(encoding="utf-8")
        for banned in ("difflib", "rapidfuzz", "Levenshtein", "SequenceMatcher", "fuzz"):
            assert banned not in source, (path.name, banned)
