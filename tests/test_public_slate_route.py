"""The public NFL slate: assembly rules (plan 17-07 task 1) and the route (task 2).

Pure assembly tests build the plain `inputs` dict by hand; the database tests use only the `nfl_live_test_*`
fixtures and never touch the live database.
"""
from datetime import datetime, timezone

import pytest

from src.lab import nfl_slate
from src.lab.nfl_slate import assemble_rows, build_record, edge_fields, needs_preview
from src.models import BacktestPrediction, ModelVersion, NflverseGame
from tests.lab._live_helpers import (done_backtest, insert_grade, insert_prediction, make_version, synthetic_graded)
from tests.lab.conftest import lab_client, lab_db  # noqa: F401  (shared fixtures live under tests/lab)

KEY = "nfl_gw_logit_perf"
KICK = datetime(2026, 11, 29, 18, 0, tzinfo=timezone.utc)


def game(gid="G1", home="KC", away="BUF", final=False, hs=None, as_=None, espn="E1"):
    return {"game_id": gid, "espn_id": espn, "home": home, "away": away, "kickoff_utc": KICK.isoformat(),
            "home_score": hs if final else None, "away_score": as_ if final else None, "final": final}


def inputs(games, official=None, replay=None, odds=None, live=None, backtest=None):
    return {"games": games, "official": official or {}, "replay": replay or {}, "odds": odds or {},
            "live": live or {"won": 0, "lost": 0, "n": 0}, "backtest": backtest}


def off(p, market=None):
    return {"p_home": p, "market_prob": market, "fit_json": {}, "values": {}}


# ---- precedence -----------------------------------------------------------------------------------------------

def test_precedence_official_over_preview():
    inp = inputs([game()], official={"G1": off(0.60, 0.50)})
    row = assemble_rows(inp, {"G1": {"p_home": 0.9, "why_parts": None}})[0]
    assert row["source"] == "official" and row["win_pct"] == 60.0 and row["pick_abbr"] == "KC"


def test_preview_used_when_no_official():
    inp = inputs([game()], odds={"E1": (-150, 130)})
    row = assemble_rows(inp, {"G1": {"p_home": 0.7, "why_parts": ["a", "b"]}})[0]
    assert row["source"] == "preview" and row["win_pct"] == 70.0 and row["why"] == "a · b"
    assert row["market_pct"] is not None and row["result"] == "none"      # a preview is never graded


def test_replayed_only_for_final_games():
    rep = {"G1": {"game_id": "G1", "p_home": 0.65, "p_market": 0.6}}
    unplayed = assemble_rows(inputs([game()], replay=rep), None)[0]
    assert unplayed["source"] is None and unplayed["win_pct"] is None
    played = assemble_rows(inputs([game(final=True, hs=24, as_=20)], replay=rep), None)[0]
    assert played["source"] == "replayed" and played["result"] == "correct" and played["why"] is None


def test_official_beats_replay_on_a_final_game():
    rep = {"G1": {"game_id": "G1", "p_home": 0.2, "p_market": 0.2}}
    row = assemble_rows(inputs([game(final=True, hs=24, as_=20)], official={"G1": off(0.7, 0.6)}, replay=rep),
                        {"G1": {"p_home": 0.1, "why_parts": None}})[0]
    assert row["source"] == "official" and row["win_pct"] == 70.0


def test_final_game_gets_no_preview():
    row = assemble_rows(inputs([game(final=True, hs=24, as_=20)]), {"G1": {"p_home": 0.8, "why_parts": None}})[0]
    assert row["source"] is None and row["result"] is None and row["home_score"] == 24
    assert row["result_text"] == "No prediction was recorded for this game."


def test_needs_preview():
    assert needs_preview(inputs([game()]))
    assert not needs_preview(inputs([game()], official={"G1": off(0.6)}))
    assert not needs_preview(inputs([game(final=True, hs=1, as_=0)]))


# ---- edge ---------------------------------------------------------------------------------------------------

def test_edge_rounding_and_highlight_5_0():
    # picked side is the away team: win 60.0, market 55.0 for that side -> exactly +5.0, highlighted
    e = edge_fields(0.40, 0.45)
    assert e["pick_home"] is False and e["win_pct"] == 60.0 and e["market_pct"] == 55.0
    assert e["edge_pts"] == 5.0 and e["edge_highlight"] is True
    e = edge_fields(0.60, 0.56)
    assert e["edge_pts"] == 4.0 and e["edge_highlight"] is False
    e = edge_fields(0.60, 0.6504)                       # -5.04 rounds to -5.0 and the rounded value decides
    assert e["edge_pts"] == -5.0 and e["edge_highlight"] is True
    e = edge_fields(0.5, 0.5)
    assert e["pick_home"] is True and e["edge_pts"] == 0.0 and e["edge_highlight"] is False
    assert edge_fields(0.5712, 0.5)["edge_pts"] == 7.1


def test_missing_market_none():
    row = assemble_rows(inputs([game()], official={"G1": off(0.6, None)}), None)[0]
    assert row["market_pct"] is None and row["edge_pts"] is None and row["edge_highlight"] is False
    assert row["win_pct"] == 60.0
    row = assemble_rows(inputs([game()], official={"G1": off(0.6, 0.0)}), None)[0]      # unusable price
    assert row["market_pct"] is None


def test_missing_espn_id():
    row = assemble_rows(inputs([game(espn=None)]), {"G1": {"p_home": 0.7, "why_parts": None}})[0]
    assert row["espn_id"] is None and row["market_pct"] is None and row["source"] == "preview"


# ---- result marks ---------------------------------------------------------------------------------------------

def test_tie_no_pick():
    row = assemble_rows(inputs([game(final=True, hs=20, as_=20)], official={"G1": off(0.6)}), None)[0]
    assert row["result"] == "no_pick" and row["home_score"] == 20


def test_correct_and_missed():
    rows = assemble_rows(inputs([game("A", final=True, hs=24, as_=20), game("B", final=True, hs=10, as_=20)],
                                official={"A": off(0.6), "B": off(0.6)}), None)
    assert [r["result"] for r in rows] == ["correct", "missed"]


def test_row_has_names_and_status():
    row = assemble_rows(inputs([game()], official={"G1": off(0.3)}), None)[0]
    assert row["home_name"] == "Kansas City Chiefs" and row["away_name"] == "Buffalo Bills"
    assert row["pick_abbr"] == "BUF" and row["status"] == "scheduled"


# ---- record strip ---------------------------------------------------------------------------------------------

def test_record_strip_flags():
    rec = build_record(inputs([], live={"won": 0, "lost": 0, "n": 0}), min_predictions=50)
    assert rec["live"]["empty"] is True and rec["live"]["provisional"] is True and rec["live"]["accuracy_pct"] is None
    rec = build_record(inputs([], live={"won": 30, "lost": 20, "n": 50},
                              backtest={"accuracy": 0.6123, "n": 800, "skill": -0.02}), min_predictions=50)
    assert rec["live"]["provisional"] is False and rec["live"]["accuracy_pct"] == 60.0
    assert rec["backtest"] == {"accuracy_pct": 61.2, "n": 800, "skill": -0.02, "window": "2023-2025",
                               "provisional_label": None}


# ---- database-backed -------------------------------------------------------------------------------------------

def _nfl_game(db, gid, season, week, home="KC", away="BUF", hs=None, as_=None, espn=None):
    db.add(NflverseGame(game_id=gid, season=season, season_type="REG", week=week, home_team=home, away_team=away,
                        home_score=hs, away_score=as_, espn=espn, kickoff_utc=KICK, gameday=KICK.replace(tzinfo=None)))


def _bt(db, run, gid, week, p, market=None, season=2026):
    db.add(BacktestPrediction(run_id=run, game_id=gid, season=season, week=week, kickoff_utc=KICK, p_home=p,
                              y_home_win=1, y_home_margin=3.0, p_market=market))


@pytest.fixture
def world(lab_db):
    run = done_backtest(lab_db, KEY)
    vid = make_version(lab_db, KEY, backtest_run_id=run)
    _nfl_game(lab_db, "2026_12_BUF_KC", 2026, 12, hs=27, as_=20, espn="E100")          # in the frozen run
    _nfl_game(lab_db, "2026_12_MIA_NYJ", 2026, 12, home="NYJ", away="MIA", hs=17, as_=14, espn="E101")  # after the freeze
    _nfl_game(lab_db, "2026_12_DEN_LV", 2026, 12, home="LV", away="DEN", espn=None)    # unplayed, no espn id
    _bt(lab_db, run, "2026_12_BUF_KC", 12, 0.64, 0.58)
    lab_db.commit()
    return lab_db, lab_db.get(ModelVersion, vid)


def test_played_game_without_official_is_replayed(world):
    db, v = world
    inp = nfl_slate.load_slate_inputs(db, v, 2026, 12)
    rows = {r["game_id"]: r for r in assemble_rows(inp, None)}
    r = rows["2026_12_BUF_KC"]
    assert r["source"] == "replayed" and r["win_pct"] == 64.0 and r["market_pct"] == 58.0 and r["edge_pts"] == 6.0
    assert r["edge_highlight"] is True and r["result"] == "correct"


def test_missed_game_after_freeze_no_prediction(world):
    db, v = world
    rows = {r["game_id"]: r for r in assemble_rows(nfl_slate.load_slate_inputs(db, v, 2026, 12), None)}
    r = rows["2026_12_MIA_NYJ"]
    assert r["source"] is None and r["home_score"] == 17 and r["away_score"] == 14
    assert r["result_text"] == "No prediction was recorded for this game." and r["win_pct"] is None


def test_unplayed_game_without_espn_id_is_safe(world):
    db, v = world
    rows = {r["game_id"]: r for r in assemble_rows(nfl_slate.load_slate_inputs(db, v, 2026, 12), None)}
    r = rows["2026_12_DEN_LV"]
    assert r["espn_id"] is None and r["source"] is None and r["status"] == "scheduled"


def test_live_record_excludes_prior_season(world):
    db, v = world
    _nfl_game(db, "2025_05_X_Y", 2025, 5, hs=10, as_=3)
    _nfl_game(db, "2026_05_X_Y", 2026, 5, hs=10, as_=3)
    p1 = insert_prediction(db, v.id, "2025_05_X_Y", 0.7)
    insert_grade(db, p1, 1, 0.7)
    p2 = insert_prediction(db, v.id, "2026_05_X_Y", 0.7)
    insert_grade(db, p2, 0, 0.7)
    db.commit()
    inp = nfl_slate.load_slate_inputs(db, v, 2026, 12)
    assert inp["live"] == {"won": 0, "lost": 1, "n": 1}


def test_official_row_wins_over_replay_in_db(world):
    db, v = world
    insert_prediction(db, v.id, "2026_12_BUF_KC", 0.55, market_prob=0.5)
    db.commit()
    rows = {r["game_id"]: r for r in assemble_rows(nfl_slate.load_slate_inputs(db, v, 2026, 12), None)}
    assert rows["2026_12_BUF_KC"]["source"] == "official" and rows["2026_12_BUF_KC"]["win_pct"] == 55.0


# ---- route ---------------------------------------------------------------------------------------------------

URL = "/analytics/nfl/slate"
FORBIDDEN = {"coefficients", "fit_json", "gate_json", "intercept", "imputer", "imputer_medians", "scaler_mean",
             "scaler_scale", "features", "features_json", "values", "spec_json", "recipe_json", "spec_hash",
             "training_window_json", "model_key", "created_by", "published_by"}


def _keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from _keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _keys(v)


@pytest.fixture(autouse=True)
def _provisional_on(monkeypatch):
    from src.config.settings import settings
    monkeypatch.setattr(settings, "lab_provisional_enabled", True)
    monkeypatch.setattr(settings, "lab_publish_require_ci", True)


@pytest.fixture(autouse=True)
def _fresh_preview_cache():
    from src.lab import nfl_preview
    nfl_preview.clear_cache()
    yield
    nfl_preview.clear_cache()


def _publish(db, *, accept=False, rows=None, metrics=None):
    from src.lab import publish as publishing
    run = done_backtest(db, KEY, metrics=metrics)
    vid = make_version(db, KEY, backtest_run_id=run)
    if rows:
        synthetic_graded(db, vid, rows, prefix=f"PUB{vid}")
    publishing.publish(db, vid, actor="user:test", accept_below_market=accept)
    return vid, run


def _week16(db, season=2026, week=13):
    for i in range(16):
        _nfl_game(db, f"{season}_{week:02d}_A{i:02d}_H{i:02d}", season, week, home="KC", away="BUF", espn=f"W{i:02d}")
    db.commit()


def _fake_preview(calls=None):
    async def fake(factory, version, season, week, now=None, **kw):
        if calls is not None:
            calls.append((season, week))
        return {f"{season}_{week:02d}_A{i:02d}_H{i:02d}": {"p_home": 0.55 + i / 100.0, "why_parts": ["x"]}
                for i in range(16)}
    return fake


def test_slate_returns_16_rows(lab_db, lab_client, monkeypatch):
    from src.api import lab_public
    _publish(lab_db)
    _week16(lab_db)
    monkeypatch.setattr(lab_public, "preview_week_async", _fake_preview())
    r = lab_client.get(URL, params={"season": 2026, "week": 13})
    assert r.status_code == 200
    body = r.json()
    assert len(body["rows"]) == 16 and all(x["source"] == "preview" for x in body["rows"])
    assert body["model"]["provisional"] is True and body["reason"] is None
    lab_public.SlateResponse.model_validate(body)
    first = body["rows"][0]
    assert first["pick_abbr"] == "KC" and first["win_pct"] == 55.0 and first["why"] == "x"
    assert first["result"] == "none" and first["market_pct"] is None      # no odds stored: explicit null


def test_no_fit_numbers_leak(lab_db, lab_client, monkeypatch):
    from src.api import lab_public
    _publish(lab_db)
    _week16(lab_db)
    monkeypatch.setattr(lab_public, "preview_week_async", _fake_preview())
    body = lab_client.get(URL, params={"season": 2026, "week": 13}).json()
    assert not (set(_keys(body)) & FORBIDDEN)
    with pytest.raises(Exception):
        lab_public.SlateResponse(season=1, week=1, rows=[], preview_hint="", provisional_help="", extra_key=1)
    with pytest.raises(Exception):
        lab_public.SlateRowOut(game_id="x", status="final", fit_json={})


def test_slate_cache_headers(lab_db, lab_client, monkeypatch):
    from src.api import lab_public
    _publish(lab_db)
    monkeypatch.setattr(lab_public, "preview_week_async", _fake_preview())
    r = lab_client.get(URL, params={"season": 2026, "week": 13})
    assert r.headers["cache-control"] == "public, max-age=60"
    assert r.headers["vary"].startswith("Authorization, Cookie")


@pytest.mark.parametrize("params", [{"season": 2015, "week": 1}, {"season": 2026, "week": 0},
                                    {"season": 2026, "week": 26}, {"season": 2101, "week": 1},
                                    {"season": "x", "week": 1}, {"week": 1}, {"season": 2026}])
def test_slate_bad_params_422(lab_client, params):
    assert lab_client.get(URL, params=params).status_code == 422


def test_slate_no_published_version(lab_db, lab_client):
    r = lab_client.get(URL, params={"season": 2026, "week": 13})
    assert r.status_code == 200
    body = r.json()
    assert body["model"] is None and body["rows"] == [] and body["reason"] == "no_published_model"
    assert body["record"] is None


def test_slate_ttl_no_refit(lab_db, lab_client, monkeypatch):
    from src.lab import live
    from tests.lab._live_helpers import prepare_league
    prepare_league(lab_db)
    _publish(lab_db)
    calls = []
    real = live.fit_pipeline_for_week

    def counting(*a, **kw):
        calls.append(1)
        return real(*a, **kw)
    monkeypatch.setattr(live, "fit_pipeline_for_week", counting)
    # the synthetic 2024 week has no final scores; pin the clock before its kickoffs so the games count as unplayed
    monkeypatch.setattr(nfl_slate, "_utcnow", lambda: datetime(2024, 1, 1, tzinfo=timezone.utc))
    first = lab_client.get(URL, params={"season": 2024, "week": 3})
    assert first.status_code == 200 and len(first.json()["rows"]) == 2
    n = len(calls)
    assert n >= 1
    again = lab_client.get(URL, params={"season": 2024, "week": 3})
    assert again.status_code == 200 and len(calls) == n       # served from the TTL cache, no second fit


def test_slate_preview_failure_is_not_a_500(lab_db, lab_client, monkeypatch):
    from src.api import lab_public
    _publish(lab_db)
    _week16(lab_db)

    async def boom(*a, **kw):
        raise RuntimeError("secret internals")
    monkeypatch.setattr(lab_public, "preview_week_async", boom)
    r = lab_client.get(URL, params={"season": 2026, "week": 13})
    assert r.status_code == 200 and all(x["source"] is None for x in r.json()["rows"])
    assert "secret" not in r.text


def test_official_row_replaces_preview_and_no_preview_compute(lab_db, lab_client, monkeypatch):
    from src.api import lab_public
    vid, _run = _publish(lab_db)
    _nfl_game(lab_db, "2026_13_BUF_KC", 2026, 13, espn="W99")
    insert_prediction(lab_db, vid, "2026_13_BUF_KC", 0.58, market_prob=0.5)
    lab_db.commit()
    calls = []
    monkeypatch.setattr(lab_public, "preview_week_async", _fake_preview(calls))
    body = lab_client.get(URL, params={"season": 2026, "week": 13}).json()
    assert body["rows"][0]["source"] == "official" and body["rows"][0]["win_pct"] == 58.0
    assert calls == []                                            # nothing left to preview


def test_below_market_accepted_publication_is_never_hidden_and_discloses(lab_db, lab_client, monkeypatch):
    from src.api import lab_public
    from src.lab import publish as publishing
    from tests.lab._live_helpers import default_backtest_metrics
    below = default_backtest_metrics() | {"skill_ci": [-0.085, -0.028], "skill_vs_market": -0.056}
    vid, _run = _publish(lab_db, accept=True, metrics=below)
    synthetic_graded(lab_db, vid, [(i % 2, 0.9 if i % 2 == 0 else 0.1, 0.5) for i in range(10)])
    monkeypatch.setattr(lab_public, "preview_week_async", _fake_preview())
    body = lab_client.get(URL, params={"season": 2026, "week": 13}).json()
    assert body["model"] is not None and body["reason"] is None
    assert body["record"]["disclosure"] == publishing.BELOW_MARKET_DISCLOSURE


def test_ordinary_provisional_publication_is_hidden_when_interval_fails(lab_db, lab_client):
    vid, _run = _publish(lab_db)
    synthetic_graded(lab_db, vid, [(i % 2, 0.9 if i % 2 == 0 else 0.1, 0.5) for i in range(10)])
    body = lab_client.get(URL, params={"season": 2026, "week": 13}).json()
    assert body["model"] is None and body["reason"] == "no_published_model"


# ---- record strip and copy (task 3) ---------------------------------------------------------------------------

def test_copy_strings_exact(lab_db, lab_client, monkeypatch):
    from src.api import lab_public
    _publish(lab_db)
    monkeypatch.setattr(lab_public, "preview_week_async", _fake_preview())
    body = lab_client.get(URL, params={"season": 2026, "week": 13}).json()
    assert body["preview_hint"] == ("Preview: computed now from the current inputs. The official number is "
                                    "recorded shortly before kickoff.")
    assert body["provisional_help"] == ("Provisional: fewer graded live games than needed to be reliable, so the "
                                        "backtest record is shown alongside.")
    assert body["record"]["backtest"]["provisional_label"] == "Provisional, backtest record only"
    assert body["record"]["backtest"]["window"] == "2023-2025"


def test_record_strip_counts_official_only(lab_db, lab_client, monkeypatch):
    from src.api import lab_public
    vid, run = _publish(lab_db)
    _nfl_game(lab_db, "2026_05_X_Y", 2026, 5, hs=10, as_=3)
    _nfl_game(lab_db, "2026_06_X_Y", 2026, 6, hs=10, as_=3)
    p = insert_prediction(lab_db, vid, "2026_05_X_Y", 0.7)
    insert_grade(lab_db, p, 1, 0.7)
    other = make_version(lab_db, KEY, version=2)                       # a second version's graded row
    q = insert_prediction(lab_db, other, "2026_06_X_Y", 0.7)
    insert_grade(lab_db, q, 0, 0.7)
    for i in range(3):                                                 # replay rows (frozen run) never count
        _bt(lab_db, run, f"2026_07_R{i}", 7, 0.8)
    lab_db.commit()
    monkeypatch.setattr(lab_public, "preview_week_async", _fake_preview())
    rec = lab_client.get(URL, params={"season": 2026, "week": 7}).json()["record"]
    assert rec["live"] == {"won": 1, "lost": 0, "n": 1, "accuracy_pct": 100.0, "provisional": True, "empty": False}
    assert rec["backtest"]["n"] == 0 or rec["backtest"]["window"] == "2023-2025"


def test_started_game_without_final_shows_no_preview():
    """Past kickoff, no final score stored yet, no official row: no 'computed now' number, and the row says why."""
    g = dict(game("G9"), started=True)
    rows = assemble_rows(inputs([g]), {"G9": {"p_home": 0.6, "why_parts": ["KC Elo edge +50"]}})
    r = rows[0]
    assert r["source"] is None and r["win_pct"] is None and r["result_text"] == nfl_slate.STARTED_TEXT
    assert nfl_slate.needs_preview(inputs([g])) is False


def test_started_flag_from_kickoff_and_clock():
    now = datetime(2026, 11, 29, 19, 0, tzinfo=timezone.utc)
    assert nfl_slate._started(KICK, now) is True
    assert nfl_slate._started(KICK, datetime(2026, 11, 29, 17, 0, tzinfo=timezone.utc)) is False
    assert nfl_slate._started(None, now) is False
