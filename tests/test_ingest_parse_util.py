import pytest

from src.ingest.parse_util import (
    fold_name, map_roster_status, parse_clock_seconds, parse_minutes, parse_signed_int,
    split_made_att, split_sacks, to_float, to_int,
)


@pytest.mark.parametrize("v,exp", [("5", 5), ("1,200", 1200), ("+5", 5), (None, None), ("", None), ("--", None), ("x", None)])
def test_to_int(v, exp):
    assert to_int(v) == exp


@pytest.mark.parametrize("v,exp", [("1.0", 1.0), (".5", 0.5), (None, None), ("--", None), ("abc", None)])
def test_to_float(v, exp):
    assert to_float(v) == exp


@pytest.mark.parametrize("v,exp", [("18/20", (18, 20)), ("36-76", (36, 76)), (None, None), ("--", None), ("abc", None), ("5", None)])
def test_split_made_att(v, exp):
    assert split_made_att(v) == exp


@pytest.mark.parametrize("v,exp", [("3-18", (3, 18)), ("0-0", (0, 0)), (None, None), ("--", None), ("3/18", None)])
def test_split_sacks(v, exp):
    assert split_sacks(v) == exp


def test_parse_minutes():
    assert parse_minutes("34") == 34.0
    assert parse_minutes("34:12") == pytest.approx(34.2)
    assert parse_minutes("--") is None and parse_minutes(None) is None and parse_minutes("a:b") is None


def test_parse_signed_int():
    assert parse_signed_int("+5") == 5
    assert parse_signed_int("-9") == -9
    assert parse_signed_int("--") is None and parse_signed_int("x") is None and parse_signed_int(None) is None


def test_parse_clock_seconds():
    assert parse_clock_seconds("34:54") == 2094
    assert parse_clock_seconds("--") is None and parse_clock_seconds("34") is None and parse_clock_seconds(None) is None


@pytest.mark.parametrize("args,kw,exp", [
    (("active", "Active", []), {}, "active"),
    ((None, None, None), {}, "active"),
    (("x", "Injured Reserve", []), {}, "ir"),
    (("x", "Active", ["Out For Season"]), {}, "ir"),
    (("x", "Active", []), {"group": "InjuredReserveOrOut"}, "ir"),
    (("x", "Suspension", []), {}, "suspended"),
    (("x", "Active", []), {"group": "suspended"}, "suspended"),
    (("inactive", "Inactive", []), {}, "inactive"),
    (("x", "Not Active", []), {}, "inactive"),
    (("x", "Free Agent", []), {}, "free_agent"),
    (("x", "Waived", []), {}, "free_agent"),
    (("x", "Released", []), {}, "free_agent"),
    (("active", "Active", ["Day-To-Day"]), {}, "active"),
    (("active", "Active", ["Out"]), {}, "active"),
    (("x", "Practice-Squad", []), {}, "active"),
    (("x", "Mystery", []), {}, "active"),
])
def test_map_roster_status(args, kw, exp):
    assert map_roster_status(*args, **kw) == exp


@pytest.mark.parametrize("raw,exp", [
    ("Luka Dončić", "luka doncic"),
    ("Michael Porter Jr.", "michael porter"),
    ("Walter Clayton Jr.", "walter clayton"),
    ("De'Aaron Fox", "deaaron fox"),
    ("Karl-Anthony Towns", "karl anthony towns"),
    ("  Gary   Payton II ", "gary payton"),
    ("C.J. McCollum", "cj mccollum"),
    (None, ""),
])
def test_fold_name(raw, exp):
    assert fold_name(raw) == exp


def test_parse_birth_date_forms():
    from datetime import date
    from src.ingest.parse_util import parse_birth_date
    assert parse_birth_date("2001-01-03T08:00Z") == date(2001, 1, 3)
    assert parse_birth_date("1999-02-28") == date(1999, 2, 28)
    assert parse_birth_date("28/2/1999") == date(1999, 2, 28)   # day first, unambiguous
    assert parse_birth_date("3/25/1999") == date(1999, 3, 25)   # month first, unambiguous
    assert parse_birth_date("5/5/1999") == date(1999, 5, 5)
    assert parse_birth_date("Feb 28, 1999") == date(1999, 2, 28)
    assert parse_birth_date("3/12/1999") is None                # order unknowable
    for bad in (None, "", "--", "garbage", "31/31/1999", "2001-13-45", 12345, {"a": 1}, "0/0/0000"):
        assert parse_birth_date(bad) is None
