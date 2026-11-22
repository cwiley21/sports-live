"""stats.nba.com apply writers: values, typed tables, links, scale guard, idempotency, no commits."""
from datetime import date, datetime

import pytest
from sqlalchemy import func, select

from src.ingest.parse_util import fold_name
from src.models import AnalyticsValue, Player, ProviderIdLink
from src.nba_analytics import stats_writers as w
from src.nba_analytics import teams
from src.nba_analytics.models import NbaLineupSeason, NbaShot, NbaShotLeagueZone
from tests._admin_helpers import make_engine_session

NOW = datetime(2026, 11, 17, 12, 0, 0)
LATER = datetime(2026, 11, 18, 12, 0, 0)
MIA, BOS = "1610612748", "1610612738"  # NBA.com ids; ESPN 14 (MIA) and 2 (BOS)


@pytest.fixture
def db():
    _engine, factory = make_engine_session()
    s = factory()
    yield s
    s.rollback()
    s.close()


def _link(db, nba_id, espn_id, status="auto"):
    db.add(ProviderIdLink(provider="nba_stats", sport="nba", entity_type="player", provider_key=nba_id,
                          internal_key=f"espn:{espn_id}", status=status, match_rule="exact_profile"))
    db.flush()


def _app_player(db, espn_id, name, birth, team="14", abbr="MIA", pos="PG"):
    db.add(Player(espn_id=espn_id, sport="nba", name=name, search_name=fold_name(name), position_abbr=pos,
                  birth_date=birth, current_team_id=team, current_team_abbr=abbr))
    db.flush()


def _values(db, metric=None):
    stmt = select(AnalyticsValue).order_by(AnalyticsValue.metric_key, AnalyticsValue.entity_key,
                                           AnalyticsValue.version)
    if metric:
        stmt = stmt.where(AnalyticsValue.metric_key == metric)
    return db.scalars(stmt).all()


def _team_adv(team=MIA, **kw):
    row = {"kind": "team_advanced", "nba_team_id": team, "gp": 20, "min": 4800.0, "poss": 2000.0,
           "off_rating": 115.2, "def_rating": 110.1, "net_rating": 5.1, "pace": 99.5, "efg_pct": 0.553,
           "ts_pct": 0.59, "tov_pct": 0.131}
    row.update(kw)
    return row


def _team_ff(team=MIA, **kw):
    row = {"kind": "team_four_factors", "nba_team_id": team, "opp_efg_pct": 0.521, "opp_tov_pct": 0.142}
    row.update(kw)
    return row


def _player_adv(pid="1000001", name="Fixture Player One", team=MIA, minutes=900.0, **kw):
    row = {"kind": "player_advanced", "nba_player_id": pid, "name": name, "nba_team_id": team, "gp": 20,
           "min": minutes, "ts_pct": 0.612, "efg_pct": 0.55, "usg_pct": 0.251, "ast_pct": 0.18,
           "tov_pct": 0.112}
    row.update(kw)
    return row


# ------------------------------------------------------------------ teams

def test_team_rows_write_planned_keys(db):
    counts = w.write_team_rows(db, [_team_adv(), _team_ff()], 2026, "REG", NOW, job_id=None)
    rows = _values(db)
    by_metric = {r.metric_key: r for r in rows}
    assert set(by_metric) == {
        "team_off_rating", "team_def_rating", "team_net_rating", "pace", "team_efg_pct",
        "team_tov_rate", "team_opp_efg_pct", "team_opp_tov_rate"}
    assert counts["new"] == 8
    one = by_metric["team_off_rating"]
    assert (one.source_key, one.entity_key, one.scope, one.period_key) == ("nba_stats", "espn:14", "season", "2026")
    assert one.value_num == pytest.approx(115.2) and one.sample_size == 2000
    # four-factors rows reuse the possessions of the advanced row from the same unit
    assert by_metric["team_opp_efg_pct"].sample_size == 2000
    assert by_metric["team_opp_efg_pct"].value_num == pytest.approx(0.521)
    assert by_metric["team_off_rating"].source_ref == "nba_stats:season:2026:REG:leaguedashteamstats"


def test_team_outside_the_thirty_is_skipped_and_counted(db):
    counts = w.write_team_rows(db, [_team_adv(team="1610612999"), _team_adv()], 2026, "REG", NOW)
    assert counts["skipped_unknown_team"] == 1
    assert {r.entity_key for r in _values(db)} == {"espn:14"}


def test_postseason_uses_pst_period(db):
    w.write_team_rows(db, [_team_adv()], 2026, "PST", NOW)
    assert {r.period_key for r in _values(db)} == {"2026:PST"}


def test_apply_twice_reports_unchanged(db):
    rows = [_team_adv(), _team_ff()]
    first = w.write_team_rows(db, rows, 2026, "REG", NOW)
    second = w.write_team_rows(db, rows, 2026, "REG", LATER)
    assert first["new"] == 8 and second == {"unchanged": 8}
    assert len(_values(db)) == 8


def test_changed_value_is_a_correction_not_an_overwrite(db):
    w.write_team_rows(db, [_team_adv()], 2026, "REG", NOW)
    counts = w.write_team_rows(db, [_team_adv(off_rating=116.0)], 2026, "REG", LATER)
    assert counts["corrected"] == 1 and counts["unchanged"] == 5
    assert [r.version for r in _values(db, "team_off_rating")] == [1, 2]


def test_missing_possessions_gives_no_sample(db):
    w.write_team_rows(db, [_team_adv(poss=None)], 2026, "REG", NOW)
    assert {r.sample_size for r in _values(db)} == {None}


def test_none_values_are_counted_not_written(db):
    counts = w.write_team_rows(db, [_team_adv(pace=None)], 2026, "REG", NOW)
    assert counts["skipped_nonfinite"] == 1 and counts["new"] == 5


def test_pct_above_scale_limit_is_rejected(db):
    # a 0-100 payload: 55.3 instead of 0.553 (the Sportradar usage_pct trap)
    counts = w.write_team_rows(db, [_team_adv(efg_pct=55.3)], 2026, "REG", NOW)
    assert counts["skipped_scale"] == 1
    assert not _values(db, "team_efg_pct")
    # ratings are not pct, so a large rating value is fine
    assert _values(db, "team_off_rating")


def test_unknown_season_type_is_rejected(db):
    with pytest.raises(ValueError):
        w.write_team_rows(db, [_team_adv()], 2026, "IST", NOW)


# ------------------------------------------------------------------ players

def test_linked_players_are_written_and_unlinked_counted(db):
    _link(db, "1000001", "A1")
    counts = w.write_player_rows(
        db, [_player_adv(), _player_adv(pid="1000002", name="Nobody Known")], 2026, "REG", NOW)
    assert counts["skipped_unlinked"] == 1 and counts["new"] == 5
    assert counts["identity_requests"] == []  # no ESPN namesake, so nothing to look up
    rows = {r.metric_key: r for r in _values(db)}
    assert set(rows) == {"ts_pct", "efg_pct", "usage_pct", "ast_rate", "tov_rate"}
    assert rows["usage_pct"].entity_key == "espn:A1" and rows["usage_pct"].value_num == pytest.approx(0.251)
    assert rows["ts_pct"].sample_size == 900
    assert rows["ts_pct"].source_ref == "nba_stats:season:2026:REG:leaguedashplayerstats"


def test_quarantined_link_does_not_get_values(db):
    _link(db, "1000001", "A1", status="quarantined")
    counts = w.write_player_rows(db, [_player_adv()], 2026, "REG", NOW)
    assert counts["skipped_unlinked"] == 1 and not _values(db)


def test_unlinked_with_namesake_requests_identity(db):
    _app_player(db, "A9", "Fixture Player Nine", None)
    rows = [_player_adv(pid="1000009", name="Fixture Player Nine"),
            _player_adv(pid="1000008", name="Someone Else", minutes=2000.0)]
    counts = w.write_player_rows(db, rows, 2026, "REG", NOW)
    assert counts["identity_requests"] == ["1000009"]
    assert not _values(db)  # no link, no values, and never a name-only link
    assert db.scalar(select(func.count()).select_from(ProviderIdLink)) == 0


def test_namesake_on_another_team_is_not_requested(db):
    _app_player(db, "A9", "Fixture Player Nine", date(1999, 1, 1), team="2", abbr="BOS")
    counts = w.write_player_rows(db, [_player_adv(pid="1000009", name="Fixture Player Nine")], 2026, "REG", NOW)
    assert counts["identity_requests"] == []


def test_identity_requests_are_capped_ordered_and_filterable(db):
    rows = []
    for i in range(45):
        _app_player(db, f"B{i}", f"Roster Name {i:02d}", None)
        rows.append(_player_adv(pid=str(2000000 + i), name=f"Roster Name {i:02d}", minutes=100.0 + i))
    counts = w.write_player_rows(db, rows, 2026, "REG", NOW)
    requests = counts["identity_requests"]
    assert len(requests) == w.MAX_IDENTITY_REQUESTS == 40
    assert requests[0] == str(2000044)  # most minutes first
    # the filter runs before the cap, so already-handled ids do not use it up
    skip = {str(2000044), str(2000043)}
    filtered = w.write_player_rows(db, rows, 2026, "REG", NOW, identity_filter=lambda p: p not in skip)
    assert len(filtered["identity_requests"]) == 40 and not skip & set(filtered["identity_requests"])
    assert "identity_requests" not in w.numeric_counts(filtered)


def test_player_pct_scale_is_rejected(db):
    _link(db, "1000001", "A1")
    counts = w.write_player_rows(db, [_player_adv(usg_pct=25.1)], 2026, "REG", NOW)
    assert counts["skipped_scale"] == 1 and counts["new"] == 4
    assert not _values(db, "usage_pct")


def test_player_apply_is_idempotent(db):
    _link(db, "1000001", "A1")
    w.write_player_rows(db, [_player_adv()], 2026, "REG", NOW)
    again = w.write_player_rows(db, [_player_adv()], 2026, "REG", LATER)
    assert again["unchanged"] == 5 and "new" not in again


def test_resolve_player_key(db):
    assert w.resolve_player_key(db, "1000001") is None
    _link(db, "1000001", "A1")
    assert w.resolve_player_key(db, "1000001") == "espn:A1"


# ------------------------------------------------------------------ on/off

def _onoff(pid="1000001", on_net=6.0, off_net=-2.5, on_min=800.0, off_min=1500.0):
    return {"kind": "onoff", "nba_team_id": MIA, "nba_player_id": pid, "on_min": on_min, "on_net": on_net,
            "off_min": off_min, "off_net": off_net}


def test_onoff_writes_three_values_with_on_minutes_as_sample(db):
    _link(db, "1000001", "A1")
    counts = w.write_onoff(db, [_onoff(), _onoff(pid="1000077")], 2026, "REG", NOW)
    assert counts["skipped_unlinked"] == 1 and counts["new"] == 3
    rows = {r.metric_key: r for r in _values(db)}
    assert rows["onoff_on"].value_num == 6.0 and rows["onoff_off"].value_num == -2.5
    assert rows["onoff_diff"].value_num == pytest.approx(8.5)  # on_net - off_net
    assert {r.sample_size for r in rows.values()} == {800}
    assert all(r.entity_key == "espn:A1" for r in rows.values())
    assert {r.period_key for r in rows.values()} == {f"2026:T{MIA}"}  # keyed per team stint


def test_traded_player_onoff_is_one_stable_series_per_team(db):
    """CR-01: the same player in two team units writes two series; re-running changes nothing."""
    _link(db, "1000001", "A1")
    stint_mia = _onoff(on_net=6.0, off_net=-2.0, on_min=900.0)
    stint_bos = dict(_onoff(on_net=-3.0, off_net=1.0, on_min=300.0), nba_team_id=BOS)
    for now in (NOW, LATER, LATER):  # unit order MIA, BOS, then the next daily run
        w.write_onoff(db, [stint_mia], 2026, "REG", now)
        w.write_onoff(db, [stint_bos], 2026, "REG", now)
    rows = _values(db, "onoff_on")
    assert [(r.period_key, r.value_num, r.sample_size, r.version) for r in rows] == sorted(
        [(f"2026:T{BOS}", -3.0, 300, 1), (f"2026:T{MIA}", 6.0, 900, 1)])  # no corrections, ever
    again = w.write_onoff(db, [stint_mia, stint_bos], 2026, "REG", LATER)
    assert again == {"unchanged": 6}
    post = w.write_onoff(db, [stint_mia], 2026, "PST", LATER)
    assert {r.period_key for r in _values(db, "onoff_on")} == {f"2026:T{MIA}", f"2026:T{BOS}", f"2026:PST:T{MIA}"}
    assert post["new"] == 3


def test_canon_linked_players_are_not_written(db):
    """WR-07: a canon: link (admin "create new") has no ESPN page; nothing may be written under it."""
    db.add(ProviderIdLink(provider="nba_stats", sport="nba", entity_type="player", provider_key="1000009",
                          internal_key="canon:77", status="created", match_rule="manual"))
    db.flush()
    assert w.resolve_player_key(db, "1000009") == "canon:77"
    adv = w.write_player_rows(db, [_player_adv(pid="1000009")], 2026, "REG", NOW)
    assert adv["skipped_non_espn"] == 1 and "new" not in adv and adv["identity_requests"] == []
    on = w.write_onoff(db, [_onoff(pid="1000009")], 2026, "REG", NOW)
    assert on == {"skipped_non_espn": 1}
    assert _values(db) == []


def test_onoff_row_without_a_team_id_is_skipped(db):
    _link(db, "1000001", "A1")
    counts = w.write_onoff(db, [dict(_onoff(), nba_team_id=None)], 2026, "REG", NOW)
    assert counts == {"skipped_unknown_team": 1} and _values(db) == []


def test_onoff_diff_needs_both_sides(db):
    _link(db, "1000001", "A1")
    counts = w.write_onoff(db, [_onoff(off_net=None)], 2026, "REG", NOW)
    assert counts["new"] == 1 and counts["skipped_nonfinite"] == 2
    assert {r.metric_key for r in _values(db)} == {"onoff_on"}


# ------------------------------------------------------------------ lineups

def _lineup(group="-1-2-3-4-5-", team=MIA, minutes=120.5, **kw):
    row = {"kind": "lineup", "nba_team_id": team, "group_id": group, "group_name": "A - B - C - D - E",
           "player_ids": group.strip("-").split("-"), "gp": 15, "min": minutes, "off_rating": 118.0,
           "def_rating": 108.0, "net_rating": 10.0}
    row.update(kw)
    return row


def test_lineups_upsert_by_primary_key(db):
    counts = w.write_lineups(db, [_lineup(), _lineup(group="-1-2-3-4-6-"), _lineup(group="-9-", minutes=None)],
                             2026, "REG", NOW)
    assert counts == {"skipped_no_minutes": 1, "upserted": 2}
    rows = db.scalars(select(NbaLineupSeason).order_by(NbaLineupSeason.group_id)).all()
    assert [r.group_id for r in rows] == ["-1-2-3-4-5-", "-1-2-3-4-6-"]
    assert rows[0].player_ids == ["1", "2", "3", "4", "5"]
    assert (rows[0].season, rows[0].season_type, rows[0].minutes, rows[0].poss) == (2026, 2, 120.5, None)

    w.write_lineups(db, [_lineup(minutes=130.0, net_rating=12.0)], 2026, "REG", LATER)
    db.expire_all()
    rows = db.scalars(select(NbaLineupSeason).order_by(NbaLineupSeason.group_id)).all()
    assert len(rows) == 2 and rows[0].minutes == 130.0 and rows[0].net_rating == 12.0
    assert rows[0].fetched_at == LATER


def test_postseason_lineups_are_a_separate_row(db):
    w.write_lineups(db, [_lineup()], 2026, "REG", NOW)
    w.write_lineups(db, [_lineup()], 2026, "PST", NOW)
    assert sorted(db.scalars(select(NbaLineupSeason.season_type)).all()) == [2, 3]


def test_lineup_duplicate_in_one_batch_does_not_crash(db):
    counts = w.write_lineups(db, [_lineup(minutes=10.0), _lineup(minutes=11.0)], 2026, "REG", NOW)
    assert counts["upserted"] == 1
    assert db.scalar(select(NbaLineupSeason.minutes)) == 11.0


# ------------------------------------------------------------------ shots and league zones

def _shot(event, player="1000001", game="0022500001", **kw):
    row = {"kind": "shot", "nba_team_id": MIA, "nba_player_id": player, "game_id": game,
           "game_event_id": event, "loc_x": -12, "loc_y": 40, "made": True, "shot_type": "2PT Field Goal",
           "zone_basic": "Restricted Area", "zone_area": "Center(C)", "zone_range": "Less Than 8 ft.",
           "distance_ft": 4}
    row.update(kw)
    return row


def test_shots_insert_once(db):
    rows = [_shot(1), _shot(2, made=False), _shot(2, player="1000002")]
    first = w.write_shots(db, rows, 2026, "REG", NOW)
    again = w.write_shots(db, rows, 2026, "REG", LATER)
    assert first["inserted"] == 3 and again["inserted"] == 0
    assert db.scalar(select(func.count()).select_from(NbaShot)) == 3
    shot = db.scalars(select(NbaShot).where(NbaShot.game_event_id == 2, NbaShot.nba_player_id == "1000001")).one()
    assert (shot.season, shot.season_type, shot.made, shot.distance_ft) == (2026, 2, False, 4.0)


def test_shots_chunk_past_one_thousand(db):
    rows = [_shot(i) for i in range(1, 2501)]
    counts = w.write_shots(db, rows, 2026, "REG", NOW)
    assert counts["inserted"] == 2500
    assert w.write_shots(db, rows, 2026, "REG", NOW)["inserted"] == 0
    assert db.scalar(select(func.count()).select_from(NbaShot)) == 2500


def test_shot_with_new_data_does_not_overwrite_stored_one(db):
    w.write_shots(db, [_shot(1, made=True)], 2026, "REG", NOW)
    w.write_shots(db, [_shot(1, made=False)], 2026, "REG", LATER)
    assert db.scalar(select(NbaShot.made)) is True  # DO NOTHING, not DO UPDATE


def test_league_zones_upsert(db):
    zone = {"kind": "shot_league_zone", "zone_basic": "Mid-Range", "fga": 100, "fgm": 41, "fg_pct": 0.41}
    bad = {"kind": "shot_league_zone", "zone_basic": "Backcourt", "fga": None, "fgm": None, "fg_pct": None}
    counts = w.write_league_zones(db, [zone, bad], 2026, "REG", NOW)
    assert counts == {"skipped_no_attempts": 1, "upserted": 1}
    w.write_league_zones(db, [{**zone, "fga": 200, "fgm": 90, "fg_pct": 0.45}], 2026, "REG", LATER)
    db.expire_all()
    row = db.scalars(select(NbaShotLeagueZone)).one()
    assert (row.fga, row.fgm, row.fg_pct, row.fetched_at) == (200, 90, 0.45, LATER)


# ------------------------------------------------------------------ identity

def _info(pid="1000001", name="Fixture Player One", birth=date(1999, 2, 28), team=MIA, pos="Guard"):
    return {"kind": "player_info", "nba_player_id": pid, "name": name, "birthdate": birth,
            "position": pos, "nba_team_id": team}


def _teams_known(db):
    for info in teams.TEAM_INFO.values():
        _app_player(db, f"T{info.id}", f"Placeholder {info.abbr}", None, team=info.id, abbr=info.abbr, pos="NA")


def test_identity_links_exact_profile_only(db):
    _teams_known(db)
    _app_player(db, "A1", "Fixture Player One", date(1999, 2, 28))
    result = w.apply_identity(db, [_info()], NOW)
    assert result["linked"] == 1 and result["awaiting_bio"] == 0
    assert w.resolve_player_key(db, "1000001") == "espn:A1"


def test_identity_birth_date_mismatch_never_links(db):
    _teams_known(db)
    _app_player(db, "A1", "Fixture Player One", date(1999, 2, 28))
    result = w.apply_identity(db, [_info(birth=date(1995, 5, 5))], NOW)
    assert result["linked"] == 0 and result["awaiting_bio"] == 0
    assert w.resolve_player_key(db, "1000001") is None


def test_identity_counts_awaiting_bio_when_espn_birth_date_missing(db):
    _teams_known(db)
    _app_player(db, "A4", "Fixture Player Four", None)
    result = w.apply_identity(db, [_info(pid="1000004", name="Fixture Player Four")], NOW)
    assert result["linked"] == 0 and result["awaiting_bio"] == 1
    assert w.resolve_player_key(db, "1000004") is None  # never a name-only link


def test_identity_ignores_other_kinds(db):
    assert w.apply_identity(db, [_team_adv()], NOW)["looked_up"] == 0


# ------------------------------------------------------------------ transaction ownership

def test_writers_never_commit(db):
    _link(db, "1000001", "A1")
    w.write_team_rows(db, [_team_adv()], 2026, "REG", NOW)
    w.write_player_rows(db, [_player_adv()], 2026, "REG", NOW)
    w.write_onoff(db, [_onoff()], 2026, "REG", NOW)
    w.write_lineups(db, [_lineup()], 2026, "REG", NOW)
    w.write_shots(db, [_shot(1)], 2026, "REG", NOW)
    w.write_league_zones(db, [{"kind": "shot_league_zone", "zone_basic": "Mid-Range", "fga": 1, "fgm": 1,
                               "fg_pct": 1.0}], 2026, "REG", NOW)
    assert db.in_transaction()
    db.rollback()
    for model in (AnalyticsValue, NbaLineupSeason, NbaShot, NbaShotLeagueZone):
        assert db.scalar(select(func.count()).select_from(model)) == 0
