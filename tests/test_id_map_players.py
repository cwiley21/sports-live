"""Phase 31 player identity: exact crosswalk / exact_profile only, 15-minute negative cache."""
from datetime import date

from src.ingest.parse_util import fold_name
from src.linking import cache as cache_mod
from src.linking.cache import NEGATIVE_TTL_SECONDS, NegativeCache, match_player_cached
from src.linking.matcher import match_player
from src.linking.records import ProviderRecord
from src.models import Player

BORN = date(1999, 1, 2)


def _player(espn="P9001", name="Zed Quarterback", born=BORN, team="LAR", pos="QB"):
    return Player(espn_id=espn, sport="nfl", name=name, search_name=fold_name(name), position_abbr=pos,
                  birth_date=born, current_team_abbr=team, current_team_id="14")


def _rec(name="Zed Quarterback", born=BORN, team="LAR", pos="QB", crosswalk=None, key="FB-P1",
         provider="fake_fallback"):
    return ProviderRecord(provider, "nfl", "player", key, name=name, team_abbr=team, position=pos,
                          birth_date=born, crosswalk=dict(crosswalk or {}))


def test_exact_crosswalk_auto_links(lab_db):
    lab_db.add(_player()); lab_db.flush()
    out = match_player(lab_db, _rec(name=None, born=None, team=None, pos=None, crosswalk={"espn": "P9001"}))
    assert (out.kind, out.rule, out.internal_key) == ("auto", "crosswalk_id", "espn:P9001")


def test_exact_profile_auto_links(lab_db):
    lab_db.add(_player()); lab_db.flush()
    out = match_player(lab_db, _rec())
    assert (out.kind, out.rule, out.internal_key) == ("auto", "exact_profile", "espn:P9001")


def test_same_name_different_birth_date_quarantines(lab_db):
    lab_db.add(_player()); lab_db.flush()
    out = match_player(lab_db, _rec(born=date(1998, 5, 5)))
    assert out.kind == "quarantine" and out.internal_key is None


def test_near_miss_spelling_quarantines_no_fuzzy(lab_db):
    lab_db.add(_player()); lab_db.flush()
    out = match_player(lab_db, _rec(name="Zed Quarterbak"))
    assert out.kind == "quarantine" and out.internal_key is None


def test_team_abbreviation_not_compared_across_providers(lab_db):
    # a fallback team code that merely resembles another abbreviation must not match
    lab_db.add(_player()); lab_db.flush()
    out = match_player(lab_db, _rec(team="LA"))
    assert out.kind == "quarantine"


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def _spy(monkeypatch):
    calls = []
    real = cache_mod.matcher.match_player

    def spy(db, rec):
        calls.append(rec.provider_key)
        return real(db, rec)

    monkeypatch.setattr(cache_mod.matcher, "match_player", spy)
    return calls


def test_negative_cache(lab_db, monkeypatch):
    clock = Clock()
    cache = NegativeCache(clock=clock)
    calls = _spy(monkeypatch)
    rec = _rec(name="Nobody Here", key="FB-MISS")
    assert match_player_cached(lab_db, rec, cache).kind == "quarantine"
    assert len(calls) == 1
    clock.now += 899
    again = match_player_cached(lab_db, rec, cache)
    assert (again.kind, again.reason) == ("quarantine", "negative_cache")
    assert len(calls) == 1
    clock.now += 2  # 901s after the first miss
    match_player_cached(lab_db, rec, cache)
    assert len(calls) == 2
    assert NEGATIVE_TTL_SECONDS == 900


def test_auto_outcome_not_cached(lab_db, monkeypatch):
    lab_db.add(_player()); lab_db.flush()
    cache = NegativeCache(clock=Clock())
    calls = _spy(monkeypatch)
    for _ in range(2):
        assert match_player_cached(lab_db, _rec(), cache).kind == "auto"
    assert len(calls) == 2 and len(cache) == 0


def test_cache_is_bounded():
    cache = NegativeCache(max_entries=5, clock=Clock())
    for i in range(20):
        cache.add(("p", "nfl", str(i)))
    assert len(cache) == 5
    assert cache.hit(("p", "nfl", "19")) and not cache.hit(("p", "nfl", "0"))
