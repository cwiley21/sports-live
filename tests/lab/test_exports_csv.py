"""CSV writer, injection guard and the inline path through the API (plan 15.1-22)."""
import csv
import io

import pytest
from sqlalchemy import func, select

from src.config.settings import settings
from src.lab import exports
from src.lab.export_datasets import DATASETS, PROVENANCE_COLUMNS
from src.models import Game, LabExport, Player, PlayerGameStat, TeamGameStat
from tests._admin_helpers import HDR, add_user, bearer
from tests.lab._league import seed_league


@pytest.fixture
def env(lab_db, lab_client, monkeypatch):
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    users = {"plain": add_user(lab_db, "plain_u"), "analyst": add_user(lab_db, "analyst_u", ["analyst"]),
             "admin": add_user(lab_db, "admin_u", ["admin"])}
    auth = {name: bearer(lab_db, user) for name, user in users.items()}
    seed_league(lab_db)
    return lab_db, lab_client, users, auth


def post(client, headers, body):
    return client.post("/lab/exports", json=body, headers={**headers, **HDR})


def parse(resp):
    return list(csv.reader(io.StringIO(resp.content.decode("utf-8"))))


# ---- pure helpers ---------------------------------------------------------------------------------------

def test_text_formula_cells_are_quoted_and_numbers_are_not():
    assert exports.format_cell("=SUM(A1)", "text") == "'=SUM(A1)"
    for lead in ("+1", "-1", "@x", "\tx", "\rx"):
        assert exports.format_cell(lead, "text") == "'" + lead
    assert exports.format_cell("plain", "text") == "plain"
    assert exports.format_cell(-3.5, "float") == -3.5
    assert exports.format_cell(-7, "int") == -7
    assert exports.format_cell(True, "bool") == "true" and exports.format_cell(None, "int") == ""


def test_csv_writes_the_quote_and_the_plain_number():
    ds = DATASETS["games"]
    row = [None] * len(ds.columns)
    row[0] = "=SUM(A1)"                               # game_id (text)
    row[list(ds.column_names).index("spread_line")] = -3.5
    out = b"".join(exports.csv_chunks(ds, [[tuple(row)]], ["g", "t", 1, "now", "{}"])).decode()
    cells = list(csv.reader(io.StringIO(out)))[1]
    assert cells[0] == "'=SUM(A1)" and cells[ds.column_names.index("spread_line")] == "-3.5"


def test_an_empty_export_still_has_every_provenance_column_in_the_header():
    ds = DATASETS["team_stats"]
    out = b"".join(exports.csv_chunks(ds, [], ["a", "b", 1, "c", "{}"])).decode()
    header = next(csv.reader(io.StringIO(out)))
    assert header == [*ds.column_names, *PROVENANCE_COLUMNS]


# ---- API ---------------------------------------------------------------------------------------------------

def test_games_export_streams_csv_with_provenance_and_records_the_row(env):
    db, client, users, auth = env
    r = post(client, auth["analyst"], {"dataset": "games", "filters": {"season_from": 2024}})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert r.headers["cache-control"] == "private, no-store"
    db.expire_all()
    export = db.execute(select(LabExport)).scalar_one()
    assert r.headers["content-disposition"] == f'attachment; filename="games-{export.id}.csv"'
    rows = parse(r)
    header, body = rows[0], rows[1:]
    assert header[-5:] == list(PROVENANCE_COLUMNS) and len(body) == 6
    first = dict(zip(header, body[0]))
    assert first["_dataset"] == "games" and first["_source_table"] == "nflverse_games"
    assert first["_export_id"] == str(export.id) and first["_filters"] == '{"season_from":2024}'
    assert export.requested_by == f"user:{users['analyst'].id}" and export.mode == "inline"
    assert export.status == "done" and export.row_count == 6 and export.format == "csv"


def test_player_and_team_stats_export(env):
    db, client, users, auth = env
    game = db.execute(select(Game)).scalars().first()
    p = Player(espn_id="p1", sport="nfl", name="X")
    db.add(p)
    db.flush()
    db.add(PlayerGameStat(player_id=p.id, game_id=game.id, sport="nfl", season=2024, team_abbr="AAA", pass_yds=250))
    db.add(TeamGameStat(team_id="1", team_abbr="AAA", game_id=game.id, sport="nfl", season=2024, points_for=24))
    db.commit()
    rows = parse(post(client, auth["analyst"], {"dataset": "player_stats", "filters": {"sport": "nfl"}}))
    rec = dict(zip(rows[0], rows[1]))
    assert len(rows) == 2 and rec["pass_yds"] == "250" and rec["_source_table"] == "player_game_stats"
    rows = parse(post(client, auth["admin"], {"dataset": "team_stats", "filters": {"team": "aaa"}}))
    assert len(rows) == 2 and dict(zip(rows[0], rows[1]))["points_for"] == "24"


def test_an_empty_result_returns_only_the_header(env):
    _, client, _, auth = env
    r = post(client, auth["analyst"], {"dataset": "team_stats"})
    rows = parse(r)
    assert r.status_code == 200 and len(rows) == 1 and rows[0][-5:] == list(PROVENANCE_COLUMNS)


def test_unknown_filter_is_422_and_nothing_is_recorded(env):
    db, client, _, auth = env
    r = post(client, auth["analyst"], {"dataset": "games", "filters": {"bogus": 1}})
    assert r.status_code == 422
    assert r.json()["error"] == "invalid_export" and r.json()["field"] == "bogus"
    assert db.execute(select(func.count()).select_from(LabExport)).scalar() == 0


def test_unknown_dataset_and_format_are_refused(env):
    _, client, _, auth = env
    r = post(client, auth["analyst"], {"dataset": "users"})
    assert r.status_code == 422 and r.json()["code"] == "unknown_dataset"
    r = post(client, auth["analyst"], {"dataset": "games", "format": "xlsx"})
    assert r.status_code == 422 and r.json()["code"] == "format_unavailable"


def test_role_and_csrf_matrix_writes_nothing(env):
    db, client, _, auth = env
    body = {"dataset": "games"}
    assert client.post("/lab/exports", json=body, headers=HDR).status_code == 401
    assert post(client, auth["plain"], body).status_code == 403
    assert client.post("/lab/exports", json=body, headers=auth["analyst"]).status_code == 403
    assert db.execute(select(func.count()).select_from(LabExport)).scalar() == 0


def test_inline_row_limit_decides_the_mode(env, monkeypatch):
    _, client, _, auth = env
    monkeypatch.setattr(settings, "lab_export_inline_max_rows", 12)
    assert post(client, auth["analyst"], {"dataset": "games"}).status_code == 200      # exactly 12 rows: inline
    monkeypatch.setattr(settings, "lab_export_inline_max_rows", 11)
    assert post(client, auth["analyst"], {"dataset": "games"}).status_code != 200      # 12 rows > 11: queued path


@pytest.mark.parametrize("fmt", ["csv", "parquet"])
def test_rows_added_after_the_probe_queue_the_export_instead_of_truncating_it(env, monkeypatch, tmp_path, fmt):
    """SRV-WR-08: the probe said inline, but more than the limit arrives; nothing is cut and nothing inline is kept."""
    from src.lab.export_writers import available_formats
    if fmt not in available_formats():
        pytest.skip("parquet writer not installed")
    db, client, _, auth = env
    monkeypatch.setattr(settings, "export_dir", str(tmp_path / "exports"))
    monkeypatch.setattr(settings, "lab_export_inline_max_rows", 11)            # 12 games exist
    monkeypatch.setattr(exports, "probe_fits_inline", lambda db, stmt: True)   # as if the 12th row came later
    r = post(client, auth["analyst"], {"dataset": "games", "format": fmt})
    assert r.status_code == 202, r.text
    assert r.json()["mode"] == "queued" and r.json()["status"] == "queued"
    db.expire_all()
    rows = db.execute(select(LabExport)).scalars().all()
    assert [(e.mode, e.status) for e in rows] == [("queued", "queued")]
    stage = tmp_path / "exports"
    assert not stage.exists() or list(stage.iterdir()) == []


# ---- plan 15.1-22 task 3: the remaining datasets ----------------------------------------------------------------

from tests.lab import _export_helpers as seeds  # noqa: E402


def rec(resp, n=1):
    rows = parse(resp)
    assert resp.status_code == 200 and len(rows) == n + 1, resp.text
    return rows[0], [dict(zip(rows[0], r)) for r in rows[1:]]


def test_advanced_metrics_export_has_no_value_json_and_quotes_text(env):
    db, client, _, auth = env
    seeds.seed_metrics(db)
    header, rows = rec(post(client, auth["analyst"], {"dataset": "advanced_metrics",
                                                       "filters": {"metric_key": "epa_per_play"}}))
    assert "value_json" not in header and "source_ref" not in header and "hidden" not in str(rows)
    assert rows[0]["value_num"] == "0.12" and rows[0]["value_text"] == "'=HYPERLINK(1)"
    assert rows[0]["_source_table"] == "analytics_values"


def test_licensed_ftn_and_sportradar_values_never_appear_in_any_export(env):
    """SRV-CR-01: FTN-derived and Sportradar trial rows in analytics_values never leave through an export."""
    db, client, _, auth = env
    seeds.seed_metrics(db)
    seeds.seed_licensed_metrics(db)
    marker = seeds.LICENSED_MARKER
    # every dataset, built directly with its default filters
    for ds_id, ds in DATASETS.items():
        f = {"source": "live", "model_version_id": 1} if ds_id == "model_predictions" else {}
        rows = db.execute(ds.build(f)).all()
        assert marker not in str(rows), ds_id
    # through the API, with and without a filter that targets the licensed rows directly
    for filters in ({}, {"source_key": "sportradar"}, {"source_key": "nflverse"},
                    {"metric_key": "team_off_play_action_rate"}, {"metric_key": "some_future_ftn_metric"},
                    {"metric_key": "team_off_rpo_rate"}):
        r = post(client, auth["analyst"], {"dataset": "advanced_metrics", "filters": filters})
        assert r.status_code == 200, r.text
        assert marker not in r.content.decode("utf-8"), filters
    _, rows = rec(post(client, auth["analyst"], {"dataset": "advanced_metrics", "filters": {}}))
    assert [r["metric_key"] for r in rows] == ["epa_per_play"]


def test_odds_and_prop_history_with_the_window_label(env):
    db, client, _, auth = env
    seeds.seed_odds_and_props(db)
    _, odds = rec(post(client, auth["analyst"], {"dataset": "game_odds_history", "filters": {"sport": "nfl"}}))
    assert odds[0]["home_ml_odds"] == "-150" and odds[0]["spread"] == "-3.0"
    _, props = rec(post(client, auth["analyst"], {"dataset": "prop_history", "filters": {"player_id": "p1"}}), 2)
    assert [p["window_label"] for p in props] == ["open", ""]           # only the ledger capture has a label
    rec(post(client, auth["analyst"], {"dataset": "prop_history",
                                       "filters": {"fetched_from": "2024-09-08", "fetched_to": "2024-09-08"}}), 2)
    rec(post(client, auth["analyst"], {"dataset": "prop_history", "filters": {"fetched_from": "2024-09-09"}}), 0)


def test_feature_snapshots_export(env):
    db, client, _, auth = env
    seeds.seed_features(db)
    _, rows = rec(post(client, auth["analyst"], {"dataset": "feature_snapshots", "filters": {"side": "home"}}))
    assert rows[0]["feature_key"] == "elo" and rows[0]["value"] == "1510.0"


def test_model_predictions_live_backtest_and_run_sources(env):
    db, client, users, auth = env
    run = seeds.seed_run(db, "cli", model_key="elo_logit")
    seeds.seed_backtest_prediction(db, run)
    mv = seeds.seed_live(db, run)
    _, live = rec(post(client, auth["analyst"], {"dataset": "model_predictions",
                                                  "filters": {"source": "live", "model_version_id": mv.id}}))
    assert live[0]["prediction_source"] == "live" and live[0]["home_won"] == "1" and live[0]["brier"] == "0.09"
    assert live[0]["_model_key"] == "m1" and live[0]["_spec_hash"] == "s" * 64 and live[0]["_run_id"] == str(run.id)
    assert live[0]["_source_table"] == "live_predictions"
    from src.lab.defaults import DEFAULT_MODELS
    key = next(iter(DEFAULT_MODELS))
    bt = seeds.seed_run(db, "cli", model_key=key)
    seeds.seed_backtest_prediction(db, bt)
    _, rows = rec(post(client, auth["analyst"], {"dataset": "model_predictions",
                                                  "filters": {"source": "default_backtest", "model_key": key}}))
    assert rows[0]["p_home"] == "0.6" and rows[0]["outcome"] == "1.0" and rows[0]["_model_key"] == key
    assert rows[0]["_run_id"] == str(bt.id) and rows[0]["_spec_hash"] == "h" * 64


def test_run_visibility_own_private_ok_other_private_same_as_missing_admin_ok(env):
    db, client, users, auth = env
    run = seeds.seed_run(db, f"user:{users['analyst'].id}")
    seeds.seed_run_prediction(db, run)
    body = {"dataset": "model_predictions", "filters": {"source": "run", "run_id": run.id}}
    _, mine = rec(post(client, auth["analyst"], body))
    assert mine[0]["p_home"] == "0.61" and mine[0]["pred_margin"] == "3.5" and mine[0]["_run_id"] == str(run.id)
    rec(post(client, auth["admin"], body))
    stranger = add_user(db, "stranger_u", ["analyst"])
    hidden = post(client, bearer(db, stranger), body)
    missing = post(client, bearer(db, stranger), {"dataset": "model_predictions",
                                                  "filters": {"source": "run", "run_id": 987654}})
    assert hidden.status_code == missing.status_code == 404
    assert hidden.content == missing.content and hidden.json() == {"error": "export_unavailable", "code": "export_unavailable", "detail": "export_unavailable"}
    db.expire_all()
    run.visibility = "public"
    db.commit()
    rec(post(client, bearer(db, stranger), body))


def test_queued_run_export_is_rechecked_with_the_requesters_identity(env, pg_db_engine, tmp_path, monkeypatch):
    from sqlalchemy.orm import sessionmaker
    db, client, users, auth = env
    monkeypatch.setattr(settings, "export_dir", str(tmp_path / "x"))
    monkeypatch.setattr(settings, "lab_export_inline_max_rows", 0)
    stranger = add_user(db, "stranger_u", ["analyst"])
    run = seeds.seed_run(db, f"user:{users['analyst'].id}")
    seeds.seed_run_prediction(db, run)
    row = LabExport(requested_by=f"user:{stranger.id}", dataset="model_predictions", format="csv",
                    filters_json={"source": "run", "run_id": run.id}, mode="queued", status="queued")
    db.add(row)
    db.commit()
    factory = sessionmaker(bind=pg_db_engine, expire_on_commit=False)
    assert exports.run_export_job(factory, row.id) == "failed"
    db.expire_all()
    assert db.get(LabExport, row.id).error == "export_unavailable"


# ---- writer registry (plan 15.1-27) ------------------------------------------------------------------------

def test_an_unknown_format_is_refused_with_the_fixed_code():
    from src.lab.export_datasets import ExportError
    from src.lab.export_writers import get_writer
    with pytest.raises(ExportError) as err:
        get_writer("xlsx")
    assert err.value.code == "format_unavailable" and err.value.field == "format"


def test_the_writer_module_does_not_import_pyarrow_at_module_level():
    import inspect
    from src.lab import export_writers
    top = "\n".join(l for l in inspect.getsource(export_writers).splitlines() if not l.startswith((" ", "\t")))
    assert "import pyarrow" not in top


def test_the_route_lists_available_formats_for_an_unknown_one(env):
    _db, client, _users, auth = env
    r = post(client, auth["analyst"], {"dataset": "games", "format": "xlsx"})
    assert r.status_code == 422 and r.json()["code"] == "format_unavailable" and "csv" in r.json()["formats"]


# ---- datasets route (plan 15.1-26) ----------------------------------------------------------------------

_FORBIDDEN_DATASET_NAMES = {"raw_json", "value_json", "source_ref", "artifact", "artifact_json", "fit_json",
                            "features_json", "spec_json", "extra_json", "metrics_json", "recipe_json", "secret",
                            "password", "token", "api_key", "email", "content_hash"}


def test_datasets_route_lists_every_dataset_and_format(env):
    _db, client, _users, auth = env
    resp = client.get("/lab/exports/datasets", headers=auth["analyst"])
    assert resp.status_code == 200
    body = resp.json()
    assert {d["id"] for d in body["datasets"]} == set(DATASETS) and len(DATASETS) == 8
    assert "csv" in body["formats"] and "parquet" in body["formats"]
    assert body["provenance_columns"] == list(PROVENANCE_COLUMNS)
    assert "private" in resp.headers["cache-control"]
    games = next(d for d in body["datasets"] if d["id"] == "games")
    assert {"name": "game_id", "kind": "text"} in games["columns"]
    season = next(f for f in games["filters"] if f["name"] == "season_from")
    assert season["kind"] == "int" and season["min"] < season["max"]
    assert next(f for f in games["filters"] if f["name"] == "sport")["choices"] == ["nfl", "nba", "mlb"]


def test_datasets_route_exposes_no_internal_names(env):
    _db, client, _users, auth = env
    body = client.get("/lab/exports/datasets", headers=auth["admin"]).json()
    for ds in body["datasets"]:
        names = {c["name"].lower() for c in ds["columns"]} | {f["name"].lower() for f in ds["filters"]}
        assert not names & _FORBIDDEN_DATASET_NAMES, ds["id"]
        assert set(ds) == {"id", "label", "restricted", "columns", "filters", "formats"}


def test_datasets_route_is_role_gated(env):
    _db, client, _users, auth = env
    assert client.get("/lab/exports/datasets").status_code == 401
    assert client.get("/lab/exports/datasets", headers=auth["plain"]).status_code == 403
