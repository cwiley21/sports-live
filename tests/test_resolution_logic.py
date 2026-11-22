from datetime import datetime, timedelta

from src.core.resolution import determine_outcome, is_ready_to_resolve, is_void

T0 = datetime(2026, 10, 11, 18, 0, 0)


def test_moneyline_cases():
    assert determine_outcome("moneyline", "KC", "KC", "BUF", 27, 20) is True
    assert determine_outcome("moneyline", "BUF", "KC", "BUF", 27, 20) is False
    assert determine_outcome("moneyline", "KC", "KC", "BUF", 20, 20) is False
    # away win, case-insensitive pick
    assert determine_outcome("moneyline", "buf", "KC", "BUF", 17, 20) is True


def test_spread_cases():
    assert determine_outcome("spread", "KC", "KC", "BUF", 27, 20, -3.5) is True
    assert determine_outcome("spread", "KC", "KC", "BUF", 22, 20, -3.5) is False
    assert determine_outcome("spread", "BUF", "KC", "BUF", 23, 20, -3.5) is True
    # push -> loss, for both sides
    assert determine_outcome("spread", "KC", "KC", "BUF", 23, 20, -3.0) is False
    assert determine_outcome("spread", "BUF", "KC", "BUF", 23, 20, -3.0) is False
    # home underdog (+2.5) covering while losing
    assert determine_outcome("spread", "KC", "KC", "BUF", 20, 21, 2.5) is True


def test_over_under_cases():
    assert determine_outcome("over_under", "OVER", "KC", "BUF", 27, 20, None, 44.5) is True
    assert determine_outcome("over_under", "UNDER", "KC", "BUF", 27, 20, None, 44.5) is False
    assert determine_outcome("over_under", "OVER", "KC", "BUF", 24, 20, None, 44.0) is False
    assert determine_outcome("over_under", "UNDER", "KC", "BUF", 24, 20, None, 44.0) is False
    assert determine_outcome("over_under", "under", "KC", "BUF", 10, 20, None, 44.5) is True


def test_fail_closed():
    assert determine_outcome("parlay", "KC", "KC", "BUF", 27, 20) is False
    assert determine_outcome("spread", "KC", "KC", "BUF", 27, 20, None, None) is False
    assert determine_outcome("over_under", "OVER", "KC", "BUF", 27, 20, None, None) is False
    assert determine_outcome("over_under", "MAYBE", "KC", "BUF", 27, 20, None, 40.5) is False


def test_is_ready_to_resolve():
    assert is_ready_to_resolve("post", T0, T0 + timedelta(hours=5)) is True
    assert is_ready_to_resolve("post", T0, T0 + timedelta(hours=2)) is False
    assert is_ready_to_resolve("in", T0, T0 + timedelta(hours=6)) is False
    assert is_ready_to_resolve(None, T0, T0 + timedelta(hours=6)) is False
    # boundary is inclusive; custom buffer honored
    assert is_ready_to_resolve("post", T0, T0 + timedelta(hours=4)) is True
    assert is_ready_to_resolve("post", T0, T0 + timedelta(hours=1), timedelta(minutes=30)) is True


def test_is_void():
    assert is_void("pre", T0, T0 + timedelta(hours=30)) is True
    assert is_void("in", T0, T0 + timedelta(hours=30)) is True
    assert is_void("post", T0, T0 + timedelta(hours=30)) is False
    assert is_void("in", T0, T0 + timedelta(hours=5)) is False
    assert is_void(None, T0, T0 + timedelta(hours=24)) is True
    assert is_void("pre", T0, T0 + timedelta(hours=1), timedelta(minutes=30)) is True
