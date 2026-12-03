from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import func, select

from src.models import NflverseParticipation
from src.nflverse import columns as C
from src.nflverse import load, parse
from tests._pgdb import file_engine, session_factory

FIX = Path(__file__).parent / "fixtures" / "nflverse"
NOW = datetime(2026, 11, 10, 12, 0, 0)
D1 = "a" * 64


@pytest.fixture
def db(tmp_path):
    engine = file_engine(tmp_path)
    session = session_factory(engine)()
    yield session
    session.close()
    engine.dispose()


def _row(gid="2025_01_DAL_PHI", play="1", route="", wp="", cov="", rushers="", mz=""):
    return {"nflverse_game_id": gid, "play_id": play, "route": route, "was_pressure": wp,
            "defense_coverage_type": cov, "number_of_pass_rushers": rushers,
            "defense_man_zone_type": mz}


def _parse(rows):
    return list(parse.parse_participation(rows))


def _fixture_rows():
    return _parse(parse.stream_rows(FIX / "pbp_participation_2025_excerpt.csv", C.PARTICIPATION_COLUMNS))


def test_columns_pinned():
    assert C.PARTICIPATION_COLUMNS == ("nflverse_game_id", "play_id", "route", "was_pressure",
                                       "defense_coverage_type", "number_of_pass_rushers",
                                       "defense_man_zone_type")


def test_fixture_parses_with_nulls_kept():
    rows = _fixture_rows()
    assert 1 <= len(rows) <= 80
    assert all(r["season"] == 2025 for r in rows)
    assert any(r["route"] is None for r in rows)
    assert any(r["was_pressure"] is None for r in rows)
    assert any(r["was_pressure"] == 1 for r in rows) and any(r["was_pressure"] == 0 for r in rows)
    assert set(rows[0]) == {"nflverse_game_id", "play_id", "season", "route", "was_pressure",
                            "defense_coverage_type", "number_of_pass_rushers",
                            "defense_man_zone_type"}


def test_was_pressure_variants():
    got = [r["was_pressure"] for r in _parse(
        [_row(play=str(i), wp=v) for i, v in enumerate(["0", "1", "TRUE", "FALSE", "true", "false", "NA", ""])])]
    assert got == [0, 1, 1, 0, 1, 0, None, None]
    with pytest.raises(ValueError):
        _parse([_row(wp="maybe")])


def test_null_text_stays_null_and_values_kept():
    r = _parse([_row(route="NA", cov=""), _row(play="2", route="GO", cov="COVER_3")])
    assert (r[0]["route"], r[0]["defense_coverage_type"]) == (None, None)
    assert (r[1]["route"], r[1]["defense_coverage_type"], r[1]["play_id"]) == ("GO", "COVER_3", 2)


def test_rusher_count_guard():
    vals = ["4", "4.0", "0", "11", "12", "-1", "", "NA", "x"]
    got = [r["number_of_pass_rushers"] for r in _parse(
        [_row(play=str(i), rushers=v) for i, v in enumerate(vals)])]
    assert got == [4, 4, 0, 11, None, None, None, None, None]
    rep = parse.ParseReport()
    list(parse.parse_participation([_row(rushers="12"), _row(play="2", rushers="3")], rep))
    assert rep.participation_rushers_out_of_range == 1


def test_man_zone_kept_verbatim():
    got = [r["defense_man_zone_type"] for r in _parse(
        [_row(play=str(i), mz=v) for i, v in enumerate(["MAN_COVERAGE", "ZONE_COVERAGE", "", "NA"])])]
    assert got == ["MAN_COVERAGE", "ZONE_COVERAGE", None, None]


def test_missing_source_keys_parse_null():
    r = {"nflverse_game_id": "2025_01_DAL_PHI", "play_id": "1"}
    out = _parse([r])[0]
    assert out["number_of_pass_rushers"] is None and out["defense_man_zone_type"] is None


def test_duplicate_key():
    with pytest.raises(parse.DuplicateKey):
        _parse([_row(), _row()])


def test_bad_game_id():
    for bad in ("", "NA", "25_01_DAL_PHI", "abcd_01_X_Y"):
        with pytest.raises(ValueError):
            _parse([_row(gid=bad)])


def test_report_counts_rows_and_nulls():
    rep = parse.ParseReport()
    list(parse.parse_participation([_row(), _row(play="2", route="GO")], rep))
    assert rep.rows == 2 and rep.nulls_by_column["route"] == 1


def _count(db, season=None):
    stmt = select(func.count()).select_from(NflverseParticipation)
    if season is not None:
        stmt = stmt.where(NflverseParticipation.season == season)
    return db.execute(stmt).scalar()


def _load(db, partition, rows):
    b = load.begin_generation(db, "participation", partition, digest=D1, size=10, header_hash="h" * 64,
                              row_total=len(rows), release_updated_at="2026-01-01T00:00:00Z", now=NOW,
                              force=True)
    load.stage_chunk(db, "participation", partition, b.generation, 0, rows)
    return load.finalize_generation(db, "participation", partition, b.generation, now=NOW)


def test_season_scoped_load(db):
    rows25 = _fixture_rows()
    other = _parse([_row(gid="2024_01_BAL_KC", play="5", route="GO", wp="TRUE", cov="COVER_1")])
    _load(db, "participation:2024", other)
    res = _load(db, "participation:2025", rows25)
    assert res.inserted == len(rows25) and res.deleted == 0
    assert _count(db, 2025) == len(rows25) and _count(db, 2024) == 1
    # reloading 2025 replaces only 2025
    res = _load(db, "participation:2025", rows25[:10])
    assert res.deleted == len(rows25) and _count(db, 2025) == 10 and _count(db, 2024) == 1


def test_foreign_season_rejected(db):
    with pytest.raises(ValueError):
        _load(db, "participation:2025", _parse([_row(gid="2024_01_BAL_KC")]))


# ----------------------------------------------------------------------------- adapter (22-03)
from src.config.settings import settings  # noqa: E402
from src.providers.base import NoopRequestContext  # noqa: E402
from src.providers.nflverse import adapter as ad  # noqa: E402
from tests.nflverse_fixture_provider import install_nflverse_fixtures  # noqa: E402

_CTX = NoopRequestContext()


@pytest.fixture(autouse=False)
def _fresh_cache():
    ad._RELEASE_CACHE.clear()
    yield
    ad._RELEASE_CACHE.clear()


def test_participation_registration():
    assert "pbp_participation" in ad.RELEASE_TAGS
    assert "participation" in ad.DATASETS and "participation" in ad._SEASONAL
    assert ad.assets_for("participation", 2025) == [
        ("pbp_participation", "pbp_participation_2025.csv", "participation")]
    assert ad.parse_partition("participation:2025") == ("participation", 2025, "participation:2025")


def test_classify_participation_gated_by_default(monkeypatch):
    assert settings.nflverse_participation_enabled is False
    assert ad._classify("pbp_participation", "pbp_participation_2025.csv") is None
    monkeypatch.setattr(settings, "nflverse_participation_enabled", True)
    assert ad._classify("pbp_participation", "pbp_participation_2025.csv") == (
        "participation", "participation:2025")
    assert ad._classify("pbp_participation", "pbp_participation_old_2023.csv") is None
    assert ad._classify("pbp_participation", "pbp_participation_2015.csv") is None
    monkeypatch.setattr(settings, "nflverse_participation_enabled", False)
    assert ad._classify("pbp_participation", "pbp_participation_2015.csv") is None


async def test_check_lists_no_participation_by_default(monkeypatch, tmp_path, _fresh_cache):
    install_nflverse_fixtures(monkeypatch, tmp_path)
    off = await ad.NflverseAdapter().fetch_analytics(
        "nfl", partition_key="check:all", cursor={}, request_context=_CTX)
    assert off.rows and not [r for r in off.rows if r["dataset"] == "participation"]
    monkeypatch.setattr(settings, "nflverse_participation_enabled", True)
    on = await ad.NflverseAdapter().fetch_analytics(
        "nfl", partition_key="check:all", cursor={}, request_context=_CTX)
    assert [r["partition"] for r in on.rows if r["dataset"] == "participation"] == ["participation:2025"]


def test_parsed_stream_participation():
    rows = list(ad._parsed_stream("participation", "participation",
                                  FIX / "pbp_participation_2025_excerpt.csv"))
    assert len(rows) > 0
    assert {"nflverse_game_id", "play_id"} <= set(rows[0])


async def test_first_unit_reuses_archive(monkeypatch, tmp_path, _fresh_cache):
    install_nflverse_fixtures(monkeypatch, tmp_path)
    adp = ad.NflverseAdapter()
    first = await adp.fetch_analytics("nfl", partition_key="participation:2025", cursor={},
                                      request_context=_CTX)
    assert first.next_cursor["row_total"] > 0

    async def no_dl(*a, **k):
        raise AssertionError("downloaded")

    monkeypatch.setattr(ad, "_download", no_dl)
    again = await adp.fetch_analytics("nfl", partition_key="participation:2025", cursor={},
                                      request_context=_CTX)
    assert again.next_cursor["files"] == first.next_cursor["files"]
    assert again.next_cursor["row_total"] == first.next_cursor["row_total"]


async def test_first_unit_downloads_without_digest(monkeypatch, tmp_path, _fresh_cache):
    install_nflverse_fixtures(monkeypatch, tmp_path)
    real_list, real_dl = ad._list_release, ad._download
    calls = []

    async def no_digest(client, tag, request_context):
        return {n: (None, s, u) for n, (_d, s, u) in (await real_list(client, tag, request_context)).items()}

    async def counting(*a, **k):
        calls.append(a[2])
        return await real_dl(*a, **k)

    monkeypatch.setattr(ad, "_list_release", no_digest)
    monkeypatch.setattr(ad, "_download", counting)
    adp = ad.NflverseAdapter()
    for _ in range(2):
        out = await adp.fetch_analytics("nfl", partition_key="participation:2025", cursor={},
                                        request_context=_CTX)
        assert out.next_cursor["row_total"] > 0
    assert calls == ["pbp_participation_2025.csv"] * 2
