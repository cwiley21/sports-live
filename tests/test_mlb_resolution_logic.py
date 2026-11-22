from datetime import datetime, timedelta, timezone

import pytest

from src.core.resolution import (
    determine_outcome,
    is_mlb_final,
    is_suspension_void,
    is_tied_moneyline,
)

START = datetime(2026, 6, 1, 18, 0, tzinfo=timezone.utc)
WINDOW = timedelta(hours=72)


def _void(status, was=False, state="post", hours=5, current=None):
    return is_suspension_void(status, was, state, START, current, START + timedelta(hours=hours), WINDOW)


@pytest.mark.parametrize("s,exp", [
    ("STATUS_FINAL", True), ("STATUS_POSTPONED", False), ("STATUS_SUSPENDED", False),
    ("STATUS_SCHEDULED", False), (None, False),
])
def test_is_mlb_final(s, exp):
    assert is_mlb_final(s) is exp


def test_is_tied_moneyline():
    assert is_tied_moneyline("moneyline", 3, 3)
    assert not is_tied_moneyline("spread", 3, 3)
    assert not is_tied_moneyline("over_under", 3, 3)
    assert not is_tied_moneyline("moneyline", 4, 3)


def test_suspension_table():
    assert _void("STATUS_FINAL", hours=5) is False
    assert _void("STATUS_POSTPONED", state="post", hours=5) is True
    assert _void("STATUS_SUSPENDED", state="post", hours=10) is True
    assert _void("STATUS_IN_PROGRESS", was=True, hours=30) is True
    assert _void("STATUS_IN_PROGRESS", was=True, hours=73) is True
    assert _void("STATUS_POSTPONED", state="pre", hours=25) is True
    assert _void("STATUS_FINAL", was=True, hours=30) is False
    assert _void("STATUS_FINAL", was=True, hours=73) is True
    assert _void("STATUS_CANCELED", hours=5) is True


def test_rescheduled_past_window():
    later = START + timedelta(days=5)
    assert _void("STATUS_SCHEDULED", state="pre", hours=10, current=later) is False
    assert _void("STATUS_SCHEDULED", state="pre", hours=73, current=later) is True


def test_push_still_loses():
    # Run line push (home -1.5 wins by exactly... use integer line) and total push fail closed.
    assert determine_outcome("spread", "NYY", "NYY", "BOS", 5, 3, spread=-2.0) is False
    assert determine_outcome("over_under", "OVER", "NYY", "BOS", 5, 3, total=8.0) is False
    assert determine_outcome("over_under", "UNDER", "NYY", "BOS", 5, 3, total=8.0) is False
