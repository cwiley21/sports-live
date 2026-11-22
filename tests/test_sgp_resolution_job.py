from tests._pgdb import pg_engine
import asyncio
from datetime import datetime, timedelta

import pytest
from sqlalchemy.orm import sessionmaker

from src.core.sgp_resolution import resolve_sgp_predictions
from src.ingest.parse_util import fold_name
from src.models import Game, Player, PlayerGameStat, PlayerProp, Prediction, SGPPick, User

T = datetime(2026, 1, 10, 20, 0, 0)  # game start


def at(h):
    return T + timedelta(hours=h)


class Env:
    def __init__(self):
        eng = pg_engine()

        self.f = sessionmaker(bind=eng, expire_on_commit=False)
        self.bank = {}
        self.calls = []
        self.n = 0

    def settle(self, db, owner, pred):
        self.calls.append(pred.id)
        self.bank[owner.id] = self.bank.get(owner.id, 0) + pred.points_awarded

    def run(self, now, **kw):
        kw.setdefault("settle_fn", self.settle)
        return asyncio.run(resolve_sgp_predictions(self.f, now=now, **kw))

    def game(self, gid="g1", sport="nba", state="post", box=True, start=T):
        db = self.f()
        g = Game(espn_id=gid, sport=sport, state=state, game_date=start,
                 box_ingested_at=(at(5) if box else None))
        db.add(g)
        db.commit()
        db.close()

    def player(self, name, espn, sport="nba"):
        db = self.f()
        p = Player(espn_id=espn, sport=sport, name=name, search_name=fold_name(name))
        db.add(p)
        db.commit()
        pid = p.id
        db.close()
        return pid

    def stat(self, pid, gid="g1", sport="nba", dnp=False, **cols):
        db = self.f()
        g = db.query(Game).filter_by(espn_id=gid, sport=sport).one()
        db.add(PlayerGameStat(player_id=pid, game_id=g.id, sport=sport, did_not_play=dnp, **cols))
        db.commit()
        db.close()

    def entry(self, legs, play="power", gid="g1", sport="nba", wager=100.0, version=2, props=None):
        """legs: list of dicts(stat_type, line, pick, name, espn) or legacy (props=True)."""
        db = self.f()
        self.n += 1
        user = User(username=f"u{self.n}", email=f"u{self.n}@x.com")
        db.add(user)
        pred = Prediction(game_id=gid, sport=sport, game_name="A @ B", prediction_type="sgp",
                          pick="sgp", play_type=play, wager_amount=wager, game_start_time=T,
                          created_at=T - timedelta(hours=2), scoring_version=version)
        pred.users.append(user)
        db.add(pred)
        db.flush()
        for lg in legs:
            prop = PlayerProp(game_id=gid, sport=sport, player_id=lg.get("espn") or "0",
                              player_name=lg["name"], team="X", stat_type=lg["stat_type"],
                              line=lg.get("prop_line", lg["line"]))
            db.add(prop)
            db.flush()
            snap = {} if version is None else dict(
                stat_type=lg["stat_type"], line=lg["line"], player_name=lg["name"],
                player_espn_id=lg.get("espn"), leg_status="pending")
            db.add(SGPPick(prediction_id=pred.id, player_prop_id=prop.id, pick=lg["pick"], **snap))
        db.commit()
        out = (pred.id, user.id)
        db.close()
        return out

    def pred(self, pid):
        db = self.f()
        p = db.get(Prediction, pid)
        db.refresh(p)
        _ = p.sgp_picks
        db.expunge(p)
        db.close()
        return p


def L(name, espn, line, pick="more", stat="player_points"):
    return dict(name=name, espn=espn, line=line, pick=pick, stat_type=stat)


@pytest.fixture
def e():
    env = Env()
    env.game()
    return env


def seed_players(e, pts):
    """pts: list of points per player p0..pN; returns legs (line 10, more)."""
    legs = []
    for i, v in enumerate(pts):
        e.seq = getattr(e, "seq", 100) + 1
        name = f"Player{chr(65 + i)}{e.seq} Smith"
        pid = e.player(name, str(e.seq))
        if v is not None:
            e.stat(pid, pts=v)
        legs.append(L(name, str(e.seq), 10))
    return legs


def test_power_3_of_3(e):
    p, u = e.entry(seed_players(e, [20, 20, 20]))
    assert e.run(at(6)) == 1
    r = e.pred(p)
    assert (r.points_awarded, r.is_correct, r.sgp_hits, r.sgp_effective_legs) == (400, True, 3, 3)
    assert e.bank[u] == 400


def test_power_2_of_3_loses(e):
    p, u = e.entry(seed_players(e, [20, 20, 1]))
    e.run(at(6))
    r = e.pred(p)
    assert (r.points_awarded, r.is_correct) == (-100, False)
    assert e.bank[u] == -100


def test_power_push_void_reprices(e):
    legs = seed_players(e, [20, 20, 10])  # third is an exact push
    p, u = e.entry(legs)
    e.run(at(6))
    r = e.pred(p)
    assert r.points_awarded == 200 and r.sgp_effective_legs == 2 and r.sgp_total_multiplier == 3
    assert [x.void_reason for x in r.sgp_picks if x.leg_status == "void"] == ["push"]


def test_power_one_effective_leg_refund(e):
    legs = seed_players(e, [20, 10])
    p, _ = e.entry(legs)
    e.run(at(6))
    r = e.pred(p)
    assert r.points_awarded == 0 and r.is_correct is None and r.void_reason == "too_few_legs"
    assert e.calls == []


@pytest.mark.parametrize("vals,pts,correct", [
    ([20] * 5, 900, True), ([20] * 4 + [1], 100, True),
    ([20] * 3 + [1, 1], -60, False), ([20] * 2 + [1] * 3, -100, False),
])
def test_flex_five_leg_tiers(e, vals, pts, correct):
    p, _ = e.entry(seed_players(e, vals), play="flex")
    e.run(at(6))
    r = e.pred(p)
    assert (r.points_awarded, r.is_correct) == (pts, correct)


def test_flex_five_with_dnp_prices_as_four(e):
    p, _ = e.entry(seed_players(e, [20, 20, 20, 20, None]), play="flex")
    e.run(at(6))
    r = e.pred(p)
    assert r.points_awarded == 400 and r.sgp_effective_legs == 4
    assert any(x.void_reason == "dnp" for x in r.sgp_picks)


def test_flex_three_with_void_refunds(e):
    p, _ = e.entry(seed_players(e, [20, 20, 10]), play="flex")
    e.run(at(6))
    r = e.pred(p)
    assert r.points_awarded == 0 and r.is_correct is None and r.void_reason == "flex_below_3_legs"
    assert e.calls == []


def test_nba_dnp_flag_and_missing_row_void(e):
    a = e.player("Dee Enpee", "1")
    e.stat(a, dnp=True)
    b = e.player("No Row", "2")
    c = e.player("Has Row", "3")
    e.stat(c, pts=30)
    d = e.player("Has Two", "4")
    e.stat(d, pts=30)
    p, _ = e.entry([L("Dee Enpee", "1", 5), L("No Row", "2", 5), L("Has Row", "3", 5), L("Has Two", "4", 5)],
                   play="flex")
    del b
    e.run(at(6))
    r = e.pred(p)
    assert sorted(x.void_reason for x in r.sgp_picks if x.leg_status == "void") == ["dnp", "dnp"]
    assert r.void_reason == "flex_below_3_legs"


def test_nfl_missing_stat_row_voids_leg():
    e = Env()
    e.game(sport="nfl")
    a = e.player("Qb One", "1", "nfl")
    e.stat(a, sport="nfl", pass_yds=300)
    e.player("Qb Two", "2", "nfl")
    c = e.player("Rb One", "3", "nfl")
    e.stat(c, sport="nfl", rush_yds=100)
    legs = [L("Qb One", "1", 250, stat="player_pass_yds"), L("Qb Two", "2", 250, stat="player_pass_yds"),
            L("Rb One", "3", 50, stat="player_rush_yds")]
    p, _ = e.entry(legs, sport="nfl")
    e.run(at(6))
    r = e.pred(p)
    assert sorted(x.leg_status for x in r.sgp_picks) == ["hit", "hit", "void"]
    assert r.points_awarded == 200


def test_combo_market_summed(e):
    a = e.player("Combo Guy", "1")
    e.stat(a, pts=20, reb=8, ast=7)
    b = e.player("Other Guy", "2")
    e.stat(b, pts=20)
    p, _ = e.entry([L("Combo Guy", "1", 34.5, stat="player_points_rebounds_assists"),
                    L("Other Guy", "2", 10)])
    e.run(at(6))
    r = e.pred(p)
    legs = {x.player_name: x for x in r.sgp_picks}
    assert legs["Combo Guy"].actual_value == 35 and legs["Combo Guy"].leg_status == "hit"


def test_join_by_espn_id_and_name_fallback(e):
    a = e.player("Totally Different", "77")
    e.stat(a, pts=30)
    b = e.player("Luka Dončić", "88")
    e.stat(b, pts=30)
    p, _ = e.entry([L("Some Old Name", "77", 10), L("Luka Doncic", None, 10)])
    e.run(at(6))
    r = e.pred(p)
    assert [x.leg_status for x in r.sgp_picks] == ["hit", "hit"]


def test_not_post_stays_open():
    e = Env()
    e.game(state="in")
    p, _ = e.entry(seed_players(e, [20, 20]))
    assert e.run(at(6)) == 0
    assert e.pred(p).resolved_at is None


def test_settle_buffer_defers_then_settles(e):
    p, u = e.entry(seed_players(e, [20, 20]))
    assert e.run(at(1)) == 0
    assert e.pred(p).resolved_at is None and e.bank == {}
    assert e.run(at(4)) == 1
    assert e.pred(p).points_awarded == 200


def test_inline_ingest_awaited_once_then_settles():
    e = Env()
    e.game(box=False)
    legs = []
    pids = []
    for i in range(2):
        pids.append(e.player(f"Ing {chr(65 + i)}", str(i)))
        legs.append(L(f"Ing {chr(65 + i)}", str(i), 10))
    p, _ = e.entry(legs)
    calls = []

    async def ingest(db, sport, espn_id):
        calls.append((sport, espn_id))
        g = db.query(Game).filter_by(espn_id=espn_id, sport=sport).one()
        for pid in pids:
            db.add(PlayerGameStat(player_id=pid, game_id=g.id, sport=sport, pts=20))
        g.box_ingested_at = at(7)
        db.commit()

    assert e.run(at(8), ingest_fn=ingest) == 1
    assert calls == [("nba", "g1")]
    assert e.pred(p).points_awarded == 200


def test_box_missing_before_and_after_24h():
    e = Env()
    e.game(box=False)
    p, u = e.entry(seed_players(e, [20, 20]))
    calls = []

    async def ingest(db, sport, espn_id):
        calls.append(1)

    assert e.run(at(10), ingest_fn=ingest) == 0
    assert calls == [1] and e.pred(p).resolved_at is None
    assert e.run(at(25), ingest_fn=ingest) == 1
    r = e.pred(p)
    assert r.void_reason == "box_unavailable" and r.points_awarded == 0 and e.bank == {}
    assert all(x.leg_status == "void" for x in r.sgp_picks)


def test_max_inline_ingests_bounded():
    e = Env()
    e.game(box=False)
    for _ in range(3):
        e.entry(seed_players(e, [20, 20]))
    calls = []

    async def ingest(db, sport, espn_id):
        calls.append(1)

    e.run(at(10), ingest_fn=ingest, max_inline_ingests=2)
    assert len(calls) == 2


@pytest.mark.parametrize("state", ["postponed", "canceled"])
def test_postponed_canceled_void(state):
    e = Env()
    e.game(state=state)
    p, _ = e.entry(seed_players(e, [20, 20]))
    assert e.run(at(1)) == 1
    r = e.pred(p)
    assert r.void_reason == state and r.points_awarded == 0 and e.bank == {}


def test_mlb_non_final_window():
    e = Env()
    e.game(sport="mlb", state="in")
    p, _ = e.entry([], sport="mlb")
    assert e.run(at(30)) == 0 and e.pred(p).resolved_at is None
    assert e.run(at(73)) == 1
    assert e.pred(p).void_reason == "not_final_24h"


def test_nba_non_final_voids_after_24h():
    e = Env()
    e.game(state="in")
    p, _ = e.entry([])
    assert e.run(at(23)) == 0
    assert e.run(at(25)) == 1
    assert e.pred(p).void_reason == "not_final_24h"


def test_stale_game_voids():
    e = Env()
    e.game(state="stale")
    p, _ = e.entry([])
    e.run(at(5))
    assert e.pred(p).void_reason == "stale"


def test_legacy_row_uses_props_line_under_flex_rules(e):
    legs = seed_players(e, [20, 20, 20, 20, 20])
    for lg in legs:
        lg["prop_line"] = 25  # props row line differs; 20 < 25 so "more" misses
        lg["line"] = 10
    legs[0]["prop_line"] = 15
    legs[1]["prop_line"] = 15
    legs[2]["prop_line"] = 15
    p, _ = e.entry(legs, play="flex", version=None)
    e.run(at(6))
    r = e.pred(p)
    assert r.sgp_hits == 3 and r.sgp_effective_legs == 5
    assert r.points_awarded == -60 and r.is_correct is False
    assert r.scoring_version is None


def test_legacy_missing_props_row_voids_leg(e, monkeypatch):
    legs = seed_players(e, [20, 20, 20, 20])
    p, _ = e.entry(legs, play="flex", version=None)
    db = e.f()
    leg = db.query(SGPPick).filter_by(prediction_id=p).first()
    missing_prop_id = leg.player_prop_id
    session_type = type(db)
    original_get = session_type.get
    db.close()

    # PostgreSQL prevents dangling prop FKs. Simulate the unavailable legacy
    # lookup while retaining real persisted picks and real settlement of all
    # remaining legs; never disable database referential integrity.
    def missing_legacy_prop(session, entity, ident, *args, **kwargs):
        if entity is PlayerProp and ident == missing_prop_id:
            return None
        return original_get(session, entity, ident, *args, **kwargs)

    monkeypatch.setattr(session_type, "get", missing_legacy_prop)
    e.run(at(6))
    r = e.pred(p)
    assert [x.void_reason for x in r.sgp_picks if x.leg_status == "void"] == ["legacy_line_missing"]
    assert r.sgp_effective_legs == 3 and r.points_awarded == 125


def test_referenced_prop_cannot_be_deleted(e):
    from sqlalchemy.exc import IntegrityError

    p, _ = e.entry(seed_players(e, [20, 20]), version=None)
    with e.f() as db:
        leg = db.query(SGPPick).filter_by(prediction_id=p).first()
        db.delete(db.get(PlayerProp, leg.player_prop_id))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
        assert db.get(PlayerProp, leg.player_prop_id) is not None


def test_idempotent(e):
    p, u = e.entry(seed_players(e, [20, 20, 20]))
    assert e.run(at(6)) == 1
    assert e.run(at(7)) == 0
    assert e.bank[u] == 400 and e.calls == [p]


def test_bad_row_does_not_stop_batch(e):
    bad, _ = e.entry(seed_players(e, [20, 20]), play="bogus")
    good, u = e.entry(seed_players(e, [20, 20]))
    assert e.run(at(6)) == 1
    assert e.pred(bad).resolved_at is None
    assert e.pred(good).points_awarded == 200


def test_snapshot_immune_to_prop_line_change(e):
    legs = seed_players(e, [20, 20])
    p, _ = e.entry(legs)
    db = e.f()
    for prop in db.query(PlayerProp).all():
        prop.line = 99
    db.commit()
    db.close()
    e.run(at(6))
    assert e.pred(p).points_awarded == 200


def test_no_transaction_open_across_inline_ingest():
    """The server kills sessions idle in a transaction (60s), so the resolver must end
    its read transaction before awaiting the inline ESPN ingest (WR-02)."""
    e = Env()
    e.game(box=False)
    p, _ = e.entry(seed_players(e, [20, 20]))
    seen = []

    async def ingest(db, sport, espn_id):
        seen.append(db.in_transaction())

    assert e.run(at(10), ingest_fn=ingest) == 0
    assert seen == [False]
    assert e.pred(p).resolved_at is None
