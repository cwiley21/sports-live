"""Player-prop snapshots (15.1-17): the four-moment rule, the writer, budget and benchmark-only readers.

No network: the props fetcher is injected and the autouse network blocker stays on.
"""
import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from src.config import settings
from src.core import odds_history
from src.lab.prop_lines import closing_line, line_asof
from src.lab.snapshots import due_prop_windows, snapshot_player_props
from src.models import LabPropWindow, PlayerPropHistory
from tests.lab._snapshot_helpers import add_upcoming_games, factory_for

NOW = datetime(2024, 9, 20, 12, 0, tzinfo=timezone.utc)
MARKS = (1440, 120, 10)


def game(espn_id, tip, state="pre"):
    return SimpleNamespace(espn_id=espn_id, state=state, game_date=tip)


def labels(games, captured=None, now=NOW):
    return [(g.espn_id, lab) for g, lab in due_prop_windows(games, captured or {}, now, MARKS, 8)]


# --- the pure rule -----------------------------------------------------------------------------

def test_rule_in_the_two_hour_window_is_t2h_and_open():
    g = game("g1", NOW + timedelta(minutes=90))
    assert labels([g]) == [("g1", "open"), ("g1", "T-2h")]
    assert labels([g], {"g1": {"open"}}) == [("g1", "T-2h")]


def test_rule_in_the_closing_window_is_only_t10m():
    g = game("g1", NOW + timedelta(minutes=5))
    assert labels([g], {"g1": {"open", "T-24h", "T-2h"}}) == [("g1", "T-10m")]


def test_rule_far_game_gets_open_only_and_t24h_inside_a_day():
    assert labels([game("g1", NOW + timedelta(days=3))]) == [("g1", "open")]
    assert labels([game("g1", NOW + timedelta(hours=20))], {"g1": {"open"}}) == [("g1", "T-24h")]


def test_rule_ignores_tipped_non_pre_and_beyond_horizon():
    games = [game("a", NOW - timedelta(minutes=1)), game("b", NOW + timedelta(hours=1), "in"),
             game("c", NOW + timedelta(days=9)), game("d", None)]
    assert labels(games) == []


def test_rule_skipped_tick_still_captures_once_while_the_window_is_open():
    g = game("g1", NOW + timedelta(minutes=8))  # the T-2h window closed, closing is open
    assert labels([g], {"g1": {"open", "T-24h"}}) == [("g1", "T-10m")]
    assert labels([g], {"g1": {"open", "T-24h", "T-10m"}}) == []


def test_rule_orders_by_tipoff_then_game_id():
    games = [game("b", NOW + timedelta(hours=5)), game("a", NOW + timedelta(hours=5)),
             game("c", NOW + timedelta(hours=1))]
    got = [g for g, _ in labels(games) if True]
    assert [g for g, _ in labels(games)][:2] == ["c", "c"]
    assert [g for g in got if g in ("a", "b")][0] == "a"


# --- the writer --------------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    monkeypatch.setattr(settings, "lab_prop_snapshot_enabled", True)
    monkeypatch.setattr(settings, "lab_prop_snapshot_marks_minutes", "1440,120,10")
    monkeypatch.setattr(settings, "lab_prop_snapshot_max_calls_per_run", 12)
    monkeypatch.setattr(settings, "lab_odds_snapshot_horizon_days", 8)
    monkeypatch.setattr(settings, "odds_api_key", "SECRET-KEY-123")


@pytest.fixture
def factory(pg_db_engine):
    return factory_for(pg_db_engine)


def props(game_id, line=24.5, n=3):
    return [SimpleNamespace(game_id=game_id, sport="nfl", player_id=f"p{i}", player_name=f"P{i}",
                            team="HHH", stat_type="passing_yards", line=line + i, price=-110,
                            source="the_odds_api") for i in range(n)]


class Fetcher:
    def __init__(self, fail=(), line=24.5, n=3):
        self.calls, self.fail, self.line, self.n = [], set(fail), line, n

    async def __call__(self, sport, game_id):
        self.calls.append((sport, game_id))
        if game_id in self.fail:
            raise RuntimeError("https://api.the-odds-api.com/?apiKey=SECRET-KEY-123")
        return props(game_id, self.line, self.n)


def ledger(db, game_id=None):
    db.rollback()
    q = select(LabPropWindow.game_id, LabPropWindow.label, LabPropWindow.captured_at,
               LabPropWindow.n_props)
    if game_id:
        q = q.where(LabPropWindow.game_id == game_id)
    return db.execute(q.order_by(LabPropWindow.game_id, LabPropWindow.label)).all()


async def test_capture_writes_history_and_ledger_tied_by_time(lab_db, factory):
    add_upcoming_games(lab_db, [("P1", NOW + timedelta(minutes=90))])
    fetch = Fetcher()
    counts = await snapshot_player_props(factory, fetch, NOW, sport="nfl")
    assert (counts["fetched"], counts["written"]) == (1, 3)
    assert fetch.calls == [("nfl", "P1")]  # one fetch serves both open and T-2h
    rows = ledger(lab_db)
    assert [r.label for r in rows] == ["T-2h", "open"] or {r.label for r in rows} == {"open", "T-2h"}
    assert all(r.n_props == 3 for r in rows)
    fetched = {h for (h,) in lab_db.execute(select(PlayerPropHistory.fetched_at)
                                            .where(PlayerPropHistory.game_id == "P1"))}
    assert fetched == {NOW.replace(tzinfo=None)}
    assert all(r.captured_at == NOW for r in rows)


async def test_second_run_in_same_window_is_idempotent(lab_db, factory):
    add_upcoming_games(lab_db, [("P2", NOW + timedelta(minutes=90))])
    await snapshot_player_props(factory, Fetcher(), NOW, sport="nfl")
    again = Fetcher()
    counts = await snapshot_player_props(factory, again, NOW + timedelta(minutes=15), sport="nfl")
    assert counts["due"] == 0 and again.calls == []
    assert len(ledger(lab_db, "P2")) == 2
    lab_db.rollback()
    assert lab_db.execute(select(func.count()).select_from(PlayerPropHistory)
                          .where(PlayerPropHistory.game_id == "P2")).scalar_one() == 3


async def test_unchanged_line_writes_no_history_but_the_ledger_records_the_capture(lab_db, factory):
    add_upcoming_games(lab_db, [("P3", NOW + timedelta(hours=20))])
    await snapshot_player_props(factory, Fetcher(), NOW, sport="nfl")  # open + T-24h
    later = NOW + timedelta(hours=18)  # T-2h window (tip in 2h)
    counts = await snapshot_player_props(factory, Fetcher(), later, sport="nfl")
    assert counts["written"] == 0 and counts["fetched"] == 1
    assert {r.label for r in ledger(lab_db, "P3")} == {"open", "T-24h", "T-2h"}


async def test_empty_props_is_a_valid_capture(lab_db, factory):
    add_upcoming_games(lab_db, [("P4", NOW + timedelta(minutes=5))])
    counts = await snapshot_player_props(factory, Fetcher(n=0), NOW, sport="nfl")
    assert counts["fetched"] == 1 and counts["written"] == 0
    assert all(r.n_props == 0 for r in ledger(lab_db, "P4"))


async def test_disabled_toggle_does_nothing(lab_db, factory, monkeypatch):
    monkeypatch.setattr(settings, "lab_prop_snapshot_enabled", False)
    add_upcoming_games(lab_db, [("P5", NOW + timedelta(minutes=5))])
    fetch = Fetcher()
    assert (await snapshot_player_props(factory, fetch, NOW, sport="nfl"))["due"] == 0
    assert fetch.calls == []


async def test_call_cap_serves_the_nearest_tipoff_first(lab_db, factory, monkeypatch):
    monkeypatch.setattr(settings, "lab_prop_snapshot_max_calls_per_run", 1)
    add_upcoming_games(lab_db, [("FAR", NOW + timedelta(hours=1)), ("NEAR", NOW + timedelta(minutes=5))])
    counts = await snapshot_player_props(factory, Fetcher(), NOW, sport="nfl")
    assert counts["fetched"] == 1 and counts["capped"] == 1
    assert ledger(lab_db, "NEAR") and not ledger(lab_db, "FAR")


async def test_failure_writes_no_ledger_row_and_logs_no_key(lab_db, factory, caplog):
    add_upcoming_games(lab_db, [("F1", NOW + timedelta(minutes=5))])
    with caplog.at_level(logging.DEBUG):
        counts = await snapshot_player_props(factory, Fetcher(fail={"F1"}), NOW, sport="nfl")
    assert counts["failed"] == 1 and not ledger(lab_db, "F1")
    text = " ".join(r.getMessage() for r in caplog.records)
    assert "apiKey" not in text and "SECRET-KEY-123" not in text and "F1" in text


async def test_a_failed_history_write_writes_no_ledger_row_and_the_window_is_retried(lab_db, factory, monkeypatch):
    add_upcoming_games(lab_db, [("H1", NOW + timedelta(minutes=5))])

    def broken(db, props, now):
        raise RuntimeError("history insert failed")

    real = odds_history._record_props
    monkeypatch.setattr(odds_history, "_record_props", broken)
    counts = await snapshot_player_props(factory, Fetcher(), NOW, sport="nfl")
    assert counts["failed"] == 1 and counts["fetched"] == 0
    assert not ledger(lab_db, "H1")                    # the closing window is not burned
    monkeypatch.setattr(odds_history, "_record_props", real)
    retry = await snapshot_player_props(factory, Fetcher(), NOW + timedelta(minutes=1), sport="nfl")
    assert retry["fetched"] == 1 and retry["written"] == 3 and ledger(lab_db, "H1")


def test_the_main_props_path_still_swallows_a_history_failure(lab_db, monkeypatch):
    monkeypatch.setattr(odds_history, "_record_props", lambda db, props, now: 1 / 0)
    assert odds_history.record_prop_snapshots(lab_db, props("S1")) == 0
    with pytest.raises(ZeroDivisionError):
        odds_history.record_prop_snapshots(lab_db, props("S1"), strict=True)
    lab_db.rollback()


async def test_three_consecutive_failures_abort_the_run(lab_db, factory):
    ids = [f"A{i}" for i in range(5)]
    add_upcoming_games(lab_db, [(i, NOW + timedelta(minutes=5 + n)) for n, i in enumerate(ids)])
    fetch = Fetcher(fail=set(ids))
    counts = await snapshot_player_props(factory, fetch, NOW, sport="nfl")
    assert counts["failed"] == 3 and len(fetch.calls) == 3


# --- readers -----------------------------------------------------------------------------------

def hist(db, game_id, at, line, pid="p1"):
    db.add(PlayerPropHistory(game_id=game_id, sport="nfl", player_id=pid, player_name="P",
                             team="HHH", stat_type="passing_yards", line=line, price=-110,
                             source="s", content_hash=f"{game_id}{at}{line}",
                             fetched_at=at.replace(tzinfo=None)))


def win(db, game_id, label, at):
    db.add(LabPropWindow(sport="nfl", game_id=game_id, label=label, captured_at=at, n_props=1))


def seeded(db, gid):
    t = NOW
    hist(db, gid, t, 20.5)
    win(db, gid, "open", t)
    hist(db, gid, t + timedelta(hours=1), 21.5)
    win(db, gid, "T-2h", t + timedelta(hours=1))
    hist(db, gid, t + timedelta(hours=2), 22.5)
    win(db, gid, "T-10m", t + timedelta(hours=2))
    db.commit()


def test_line_asof_excludes_the_closing_window(lab_db):
    seeded(lab_db, "R1")
    got = line_asof(lab_db, "nfl", "R1", "p1", "passing_yards", NOW + timedelta(hours=5))
    assert got["line"] == 21.5 and got["label"] == "T-2h"


def test_line_asof_rejects_a_row_at_as_of(lab_db):
    seeded(lab_db, "R2")
    got = line_asof(lab_db, "nfl", "R2", "p1", "passing_yards", NOW + timedelta(hours=1))
    assert got["line"] == 20.5  # the row stamped exactly at as_of is not eligible
    assert line_asof(lab_db, "nfl", "R2", "p1", "passing_yards", NOW) is None


def test_closing_line_returns_the_closing_capture(lab_db):
    seeded(lab_db, "R3")
    got = closing_line(lab_db, "nfl", "R3", "p1", "passing_yards")
    assert got["line"] == 22.5 and got["label"] == "T-10m"
    assert closing_line(lab_db, "nfl", "R3", "nobody", "passing_yards") is None


def test_closing_line_uses_the_standing_line_when_unchanged_at_close(lab_db):
    hist(lab_db, "R4", NOW, 20.5)
    win(lab_db, "R4", "open", NOW)
    win(lab_db, "R4", "T-10m", NOW + timedelta(hours=3))  # no history row at the close
    lab_db.commit()
    assert closing_line(lab_db, "nfl", "R4", "p1", "passing_yards")["line"] == 20.5


def test_line_asof_accepts_naive_as_of_as_utc_and_none_when_empty(lab_db):
    seeded(lab_db, "R5")
    naive = (NOW + timedelta(hours=1, minutes=30)).replace(tzinfo=None)
    assert line_asof(lab_db, "nfl", "R5", "p1", "passing_yards", naive)["line"] == 21.5
    assert line_asof(lab_db, "nfl", "NOPE", "p1", "passing_yards", NOW) is None
