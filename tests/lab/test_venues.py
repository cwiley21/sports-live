"""Static venue table and its pure helpers (D-04, D-07, R-04)."""
import csv
import gzip
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import select

from src.lab.venues import (
    VENUES, Venue, get_venue, haversine_miles, is_weather_exposed, tz_shift_hours,
)
from src.models import NflverseGame

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "nflverse"


def _fixture_stadium_ids() -> set:
    with open(FIX / "games_excerpt.csv", encoding="utf-8", newline="") as fh:
        return {r["stadium_id"] for r in csv.DictReader(fh)}


def test_every_fixture_stadium_resolves():
    ids = _fixture_stadium_ids()
    assert {"DEN00", "PHI00", "SEA00", "DAL00"} <= ids
    for stadium_id in ids:
        venue = get_venue(stadium_id)
        assert isinstance(venue, Venue) and venue.stadium_id == stadium_id


def test_unknown_or_empty_id_returns_none():
    assert get_venue("ZZZ99") is None
    assert get_venue(None) is None
    assert get_venue("") is None


def test_table_is_well_formed():
    from zoneinfo import ZoneInfo
    assert len(VENUES) >= 60
    for key, v in VENUES.items():
        assert key == v.stadium_id
        # Bounds cover North America, Europe, Mexico, Sao Paulo / Rio and Melbourne neutral sites.
        assert -45 <= v.lat <= 60, key
        assert -125 <= v.lon <= 150, key
        assert v.roof_default in ("outdoors", "dome", "retractable"), key
        assert v.name
        ZoneInfo(v.tz)  # raises ZoneInfoNotFoundError for a bad IANA name


def test_home_stadium_coordinates_are_inside_the_united_states_box():
    # Every non-neutral stadium used by a 2016-2025 home team sits in the continental US or Toronto.
    for key in ("DEN00", "PHI00", "SEA00", "NYC01", "LAX01", "MIA00", "GNB00", "VEG00", "BUF00"):
        v = VENUES[key]
        assert 24 <= v.lat <= 50 and -125 <= v.lon <= -66, key


def test_known_distances():
    den, phi = VENUES["DEN00"], VENUES["PHI00"]
    miles = haversine_miles(den.lat, den.lon, phi.lat, phi.lon)
    assert miles == pytest.approx(1550, rel=0.03)
    assert haversine_miles(den.lat, den.lon, den.lat, den.lon) == 0.0
    # Symmetric, and London to Frankfurt is roughly 400 miles.
    lon, fra = VENUES["LON02"], VENUES["FRA00"]
    there = haversine_miles(lon.lat, lon.lon, fra.lat, fra.lon)
    assert there == pytest.approx(haversine_miles(fra.lat, fra.lon, lon.lat, lon.lon))
    assert there == pytest.approx(400, rel=0.08)


def test_tz_shift_pacific_to_eastern_is_three_hours_in_any_season():
    january = datetime(2025, 1, 12, 18, 0, tzinfo=timezone.utc)
    july = datetime(2025, 7, 13, 18, 0, tzinfo=timezone.utc)
    assert tz_shift_hours("America/Los_Angeles", "America/New_York", january) == 3.0
    assert tz_shift_hours("America/Los_Angeles", "America/New_York", july) == 3.0
    assert tz_shift_hours("America/New_York", "America/Los_Angeles", july) == -3.0
    assert tz_shift_hours("America/Chicago", "America/Chicago", july) == 0.0


def test_tz_shift_respects_different_daylight_saving_rules():
    # London is UTC+0 in January, UTC+1 in September; Eastern is UTC-5 then UTC-4.
    jan = datetime(2025, 1, 12, 18, 0, tzinfo=timezone.utc)
    sep = datetime(2025, 9, 28, 13, 0, tzinfo=timezone.utc)
    assert tz_shift_hours("America/New_York", "Europe/London", jan) == 5.0
    assert tz_shift_hours("America/New_York", "Europe/London", sep) == 5.0
    # Arizona has no daylight saving: Phoenix to Denver is 0 in winter and 1 hour in summer.
    assert tz_shift_hours("America/Phoenix", "America/Denver", jan) == 0.0
    assert tz_shift_hours("America/Phoenix", "America/Denver",
                          datetime(2025, 7, 13, 18, 0, tzinfo=timezone.utc)) == 1.0


def test_tz_shift_accepts_naive_datetime_as_utc():
    assert tz_shift_hours("America/Los_Angeles", "America/New_York", datetime(2025, 1, 12, 18)) == 3.0


@pytest.mark.parametrize("roof,default,expected", [
    ("dome", "outdoors", False),
    ("closed", "retractable", False),
    ("open", "retractable", True),
    ("outdoors", "dome", True),
    (None, "outdoors", True),      # no schedule value: use the venue default
    ("", "dome", False),
    (None, "retractable", False),  # unknown roof state is never treated as exposed
    ("OPEN", "retractable", True),
])
def test_is_weather_exposed_truth_table(roof, default, expected):
    assert is_weather_exposed(roof, default) is expected


def test_venue_table_is_static_with_no_network_imports():
    source = (Path(__file__).resolve().parents[2] / "src" / "lab" / "venues.py").read_text(encoding="utf-8")
    for banned in ("import requests", "import httpx", "import urllib", "http://", "https://"):
        assert banned not in source


def test_every_stadium_in_the_postgres_schedule_is_in_venues(lab_db):
    ids = {s for (s,) in lab_db.execute(select(NflverseGame.stadium_id).distinct()) if s}
    if not ids:
        pytest.skip("nflverse_games is empty in the test database")
    assert ids <= set(VENUES), sorted(ids - set(VENUES))


def test_fixture_import_then_check_against_venues(lab_db):
    # Exercises the same query as above with real rows so the check cannot stay skipped forever.
    from tests.lab.test_games_ingest_columns import _import, _parsed
    _import(lab_db, _parsed())
    ids = {s for (s,) in lab_db.execute(select(NflverseGame.stadium_id).distinct()) if s}
    assert ids and ids <= set(VENUES)


def test_full_downloaded_schedule_is_covered_when_present():
    # The nflverse downloader keeps the raw games.csv.gz on this machine. When it is there, every
    # stadium_id in it (all seasons, including neutral sites) must have a venue. Skipped on a
    # clean checkout or CI where the file does not exist.
    from src.config.settings import settings
    folder = Path(settings.nflverse_data_dir) / "ref" / "ref_all"
    if not folder.is_dir():
        pytest.skip("no downloaded nflverse reference files on this machine")
    ids: set = set()
    for path in folder.glob("*.csv.gz"):
        with gzip.open(path, "rt", encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            if reader.fieldnames and "stadium_id" in reader.fieldnames:
                ids |= {r["stadium_id"] for r in reader if r["stadium_id"] not in ("", "NA")}
    if not ids:
        pytest.skip("no games file in the nflverse download folder")
    assert ids <= set(VENUES), sorted(ids - set(VENUES))
