"""Preview builder and status helpers (13-12 Task 1)."""
import json
from datetime import datetime, timedelta

import pytest

from src.analytics import registry
from src.analytics.metrics import nba_sportradar
from src.analytics.store import AnalyticsValueIn, write_value
from src.config import settings
from src.models import CanonicalEntity, Player, ProviderHealth, ProviderIdLink
from src.providers.sportradar import teams
from src.providers.sportradar.http import AUTH_REJECTED_PREFIX
from src.sportradar import preview, status
from tests._admin_helpers import make_engine_session

NOW = datetime(2026, 11, 12, 12, 0, 0)
FORBIDDEN = {"source_key", "source_ref", "job_id", "content_hash"}


@pytest.fixture
def reg():
    state = registry.snapshot_state()
    registry._metrics.clear()
    registry._loaded = True
    nba_sportradar.register()
    yield
    registry.restore_state(state)


@pytest.fixture
def db(reg):
    _, Session = make_engine_session()
    s = Session()
    yield s
    s.close()


def put(db, key, value, *, entity="team", metric="team_net_rating", period="2026", source="sportradar",
        sample=40, fetched=None, calc=None):
    fetched = fetched or NOW - timedelta(days=1)
    v = AnalyticsValueIn(metric_key=metric, source_key=source, sport="nba", entity_type=entity, entity_key=key,
                         scope="season", period_key=period, value_num=value, sample_size=sample,
                         fetched_at=fetched, available_at=fetched, source_ref="https://api.sportradar.com/x",
                         job_id=7)
    return write_value(db, v, calc_version=calc)


def seed_teams(db, n, **kw):
    ids = sorted(teams.all_espn_ids())[:n]
    for i, e in enumerate(ids):
        put(db, f"espn:{e}", float(i), **kw)
    db.commit()
    return ids


def test_defaults_sort_and_no_internal_keys(db):
    seed_teams(db, 30)
    out = preview.build_preview(db, now=NOW)
    assert out["applied"] == {"period_key": "2026", "entity_type": "team", "metric_key": "team_net_rating"}
    vals = [r["value"] for r in out["rows"]]
    assert vals == sorted(vals, reverse=True) and out["total"] == 30 and len(out["rows"]) == 30
    assert out["rows"][0]["entity_name"] in {teams.team_display(e)[0] for e in teams.all_espn_ids()}
    assert json.loads(json.dumps(out))
    text = json.dumps(out)
    for k in FORBIDDEN:
        assert k not in text
    assert "api.sportradar.com" not in text


def test_league_avg_needs_30_teams(db):
    seed_teams(db, 30)
    full = preview.build_preview(db, now=NOW)
    assert full["rows"][0]["league_avg"] == pytest.approx(14.5)
    assert full["rows"][0]["teams_stored"] == 30


def test_partial_teams_gives_null_avg(db):
    seed_teams(db, 12)
    out = preview.build_preview(db, now=NOW)
    assert all(r["league_avg"] is None and r["teams_stored"] == 12 for r in out["rows"])


def test_stale_flag_and_version_collapse(db):
    e = sorted(teams.all_espn_ids())[0]
    put(db, f"espn:{e}", 1.0, fetched=NOW - timedelta(days=11))
    put(db, f"espn:{e}", 2.0, fetched=NOW - timedelta(days=11))
    db.commit()
    out = preview.build_preview(db, now=NOW)
    assert len(out["rows"]) == 1 and out["rows"][0]["value"] == 2.0 and out["rows"][0]["is_stale"] is True


def test_other_source_never_returned(db):
    e = sorted(teams.all_espn_ids())[0]
    put(db, f"espn:{e}", 5.0, source="derived", metric="team_ts_pct")
    db.commit()
    out = preview.build_preview(db, metric_key="team_ts_pct", now=NOW)
    assert out["rows"] == [] and out["total"] == 0 and out["applied"]["period_key"] is None


def test_paging_and_ties(db):
    ids = seed_teams(db, 6)
    page = preview.build_preview(db, limit=2, offset=2, now=NOW)
    assert page["total"] == 6 and len(page["rows"]) == 2
    assert page["rows"][0]["value"] == 3.0


def test_season_options_order_and_labels(db):
    e = sorted(teams.all_espn_ids())[0]
    for p in ("2025", "2026:PST", "2026", "2025:PIT"):
        put(db, f"espn:{e}", 1.0, period=p)
    db.commit()
    keys = [o["period_key"] for o in preview.build_preview(db, now=NOW)["season_options"]]
    assert keys == ["2026", "2026:PST", "2025", "2025:PIT"]
    assert preview.season_label("2026") == "2026-27 regular season"
    assert preview.season_label("2025:IST") == "2025-26 in-season tournament"
    assert preview.season_label("2026:PRE") == "2026-27 preseason"


def test_players_names_alias_and_search(db):
    db.add(Player(espn_id="11", sport="nba", name="Luka Dončić", current_team_abbr="DAL"))
    db.add(Player(espn_id="12", sport="nba", name="Other Guy", current_team_abbr="BOS"))
    c = CanonicalEntity(entity_type="player", sport="nba", display_name="Canon Kid")
    db.add(c)
    db.commit()
    for key, v in (("espn:11", 0.6), ("espn:12", 0.5), (f"canon:{c.id}", 0.4)):
        put(db, key, v, entity="player", metric="ts_pct")
    db.commit()
    out = preview.build_preview(db, entity_type="player", now=NOW)
    assert out["applied"]["metric_key"] == "ts_pct"
    assert [r["entity_name"] for r in out["rows"]] == ["Luka Dončić", "Other Guy", "Canon Kid"]
    assert out["rows"][0]["team_alias"] == "DAL" and out["rows"][2]["team_alias"] is None
    hit = preview.build_preview(db, entity_type="player", q="doncic", now=NOW)
    assert [r["entity_name"] for r in hit["rows"]] == ["Luka Dončić"] and hit["total"] == 1
    assert hit["rows"][0]["league_avg"] is None


def test_q_ignored_for_teams(db):
    seed_teams(db, 3)
    assert preview.build_preview(db, q="zzz", now=NOW)["total"] == 3


def test_status_auth_rejected(db):
    assert status.auth_rejected(db) is False
    db.add(ProviderHealth(provider="sportradar", job_type="t", last_failure_at=NOW,
                          last_error=f"SportradarAuthError: {AUTH_REJECTED_PREFIX} (HTTP 403)"))
    db.commit()
    assert status.auth_rejected(db) is True
    row = db.get(ProviderHealth, ("sportradar", "t"))
    row.last_success_at = NOW + timedelta(hours=1)
    db.commit()
    assert status.auth_rejected(db) is False
    row.last_success_at = None
    row.last_error = "timeout"
    db.commit()
    assert status.auth_rejected(db) is False


def test_status_unlinked_and_enabled(db, monkeypatch):
    def link(i, st, et="player", prov="sportradar"):
        db.add(ProviderIdLink(provider=prov, sport="nba", entity_type=et, provider_key=f"k{i}",
                              internal_key=f"espn:{i}" if st in ("auto", "confirmed", "created") else None,
                              status=st, match_rule="none"))
    for i, st in enumerate(["auto", "confirmed", "created", "quarantined", "rejected"]):
        link(i, st)
    link(9, "quarantined", et="team")
    link(10, "quarantined", prov="other")
    db.commit()
    assert status.unlinked_player_count(db) == 2
    monkeypatch.setattr(settings, "sportradar_enabled", True)
    assert status.provider_enabled() is True
    monkeypatch.setattr(settings, "sportradar_enabled", False)
    assert status.provider_enabled() is False


def test_fetched_at_is_sent_as_utc(db):
    """WR-02: naive-UTC timestamps carry a Z so the browser does not read them as local time."""
    from datetime import timezone
    seed_teams(db, 3)
    out = preview.build_preview(db, now=NOW)
    assert out["rows"] and all(r["fetched_at"].endswith("Z") for r in out["rows"])
    assert preview.utc_iso(None) is None
    aware = datetime(2026, 1, 1, 7, 0, tzinfo=timezone(timedelta(hours=2)))
    assert preview.utc_iso(aware) == "2026-01-01T05:00:00Z"


def test_small_samples_rank_last_and_skip_league_avg(db):
    # Live 2026-11-13: a player with 1 game led usage at 42.6%. Below-min-sample entities are listed
    # after qualified ones, flagged, and left out of the league average.
    ids = seed_teams(db, 30)  # values 0..29, sample 40 games (min_sample for team metrics is 10)
    put(db, f"espn:{ids[0]}", 99.0, sample=2)  # newer version of team 0: huge value, tiny sample
    db.commit()
    out = preview.build_preview(db, now=NOW)
    rows = out["rows"]
    assert rows[0]["value"] == 29.0 and rows[0]["below_min_sample"] is False
    assert rows[-1]["value"] == 99.0 and rows[-1]["below_min_sample"] is True
    assert rows[-1]["min_sample"] == 10
    assert rows[0]["league_avg"] == pytest.approx(sum(range(1, 30)) / 29)
