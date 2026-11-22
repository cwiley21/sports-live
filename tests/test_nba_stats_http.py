"""Offline tests for the stats.nba.com HTTP layer (MockTransport only, no network)."""
import asyncio

import httpx
import pytest

from src.config.settings import Settings, settings
from src.providers.base import ProviderThrottled, ProviderTransientError
from src.providers.stats_nba import http
from tests._nba_stats_helpers import mock_client, reset_http_state, resp, run_get

OK = {"resultSets": [{"name": "X", "headers": ["A"], "rowSet": [[1]]}]}
SECRET = "SECRET-BODY-MARKER-9f3a"


@pytest.fixture(autouse=True)
def state(monkeypatch):
    monkeypatch.setattr(settings, "nba_stats_min_interval_seconds", 3.0)
    monkeypatch.setattr(settings, "nba_stats_jitter_seconds", 1.0)
    clock = reset_http_state(monkeypatch)
    yield clock
    http.reset_state()


def _timeout(request):
    raise httpx.ReadTimeout("slow", request=request)


def _calls(handler, **kw):
    calls = []
    try:
        run_get(handler, calls=calls, **kw)
    except Exception as exc:
        return calls, exc
    return calls, None


def test_headers_and_url():
    calls = []
    out = run_get(resp(200, json=OK), params={"Season": "2025-26", "LeagueID": "00"}, calls=calls)
    assert out == OK
    req = calls[0]
    assert req.headers["referer"] == "https://www.nba.com/"
    assert req.headers["origin"] == "https://www.nba.com"
    assert "Mozilla" in req.headers["user-agent"]
    assert req.headers["accept-encoding"] == "gzip, deflate"
    assert "br" not in req.headers["accept-encoding"]
    assert not [h for h in req.headers if h.lower().startswith("x-nba-stats")]
    assert req.url.scheme == "https" and req.url.host == "stats.nba.com"
    assert req.url.path == "/stats/leaguedashteamstats"
    assert req.url.params["Season"] == "2025-26"


@pytest.mark.parametrize("bad", ["", "Leaguedash", "a/b", "a b", "a?x=1", "../x", "a.b", "a\n"])
def test_bad_endpoint_raises_before_request(bad):
    calls, exc = _calls(resp(200, json=OK), endpoint=bad)
    assert isinstance(exc, ValueError) and calls == []


def test_bad_params_raise_before_request():
    calls, exc = _calls(resp(200, json=OK), params={"Season": ["x"]})
    assert isinstance(exc, ValueError) and calls == []


@pytest.mark.parametrize(
    "handler, exc_type",
    [
        (_timeout, ProviderTransientError),
        (lambda r: (_ for _ in ()).throw(httpx.ConnectError("no", request=r)), ProviderTransientError),
        (resp(403, text=SECRET), http.StatsNbaBlocked),
        (resp(429, text=SECRET), ProviderThrottled),
        (resp(301, headers={"location": "https://evil.example/"}), ValueError),
        (resp(302, headers={"location": "https://evil.example/"}), ValueError),
        (resp(400, text=SECRET), ValueError),
        (resp(200, text=f"<html>{SECRET}</html>"), ValueError),
        (resp(200, json={"nope": SECRET}), ValueError),
        (resp(200, json=[SECRET]), ValueError),
    ],
)
def test_status_map_and_no_leak(handler, exc_type):
    calls, exc = _calls(handler)
    assert type(exc) is exc_type or isinstance(exc, exc_type)
    assert SECRET not in str(exc) and "evil.example" not in str(exc) and "Season" not in str(exc)


def test_blocked_is_a_transient_subclass_and_throttle_is_not_blocked():
    assert issubclass(http.StatsNbaBlocked, ProviderTransientError)
    assert not issubclass(ProviderThrottled, http.StatsNbaBlocked)


def test_redirect_not_followed():
    calls, exc = _calls(resp(302, headers={"location": "https://evil.example/x"}))
    assert isinstance(exc, ValueError)
    assert len(calls) == 1 and calls[0].url.host == "stats.nba.com"


@pytest.mark.parametrize("status", [500, 503])
def test_5xx_retries_twice_then_raises(status, state):
    calls, exc = _calls(resp(status, text=SECRET))
    assert isinstance(exc, ProviderTransientError) and not isinstance(exc, ProviderThrottled)
    assert len(calls) == 3  # first try plus at most 2 retries
    assert [s for s in state.sleeps if s >= 10] == [10.0, 30.0]


def test_no_retry_for_403_429_400_and_non_json():
    for handler in (resp(403), resp(429), resp(400), resp(200, text="nope")):
        calls, exc = _calls(handler)
        assert exc is not None and len(calls) == 1


def test_5xx_then_success_returns():
    seq = iter([httpx.Response(503), httpx.Response(200, json=OK)])
    out = run_get(lambda r: next(seq))
    assert out == OK


def test_body_cap_stops_reading():
    consumed = []
    chunk = b"x" * (1024 * 1024)

    async def body():
        for i in range(100):
            consumed.append(i)
            yield chunk

    calls, exc = _calls(lambda r: httpx.Response(200, content=body()))
    assert isinstance(exc, ValueError) and "too large" in str(exc)
    assert len(consumed) <= http.MAX_BODY_BYTES // len(chunk) + 2


def test_declared_oversize_content_length_rejected_unread():
    calls, exc = _calls(resp(200, content=b"{}", headers={"content-length": str(http.MAX_BODY_BYTES + 1)}))
    assert isinstance(exc, ValueError) and "too large" in str(exc)


def test_pacing_waits_min_interval_and_jitter(monkeypatch, state):
    monkeypatch.setattr(http, "_uniform", lambda a, b: 0.75)
    run_get(resp(200, json=OK))
    assert state.sleeps == []  # first call never waits
    run_get(resp(200, json=OK))
    assert len(state.sleeps) == 1 and state.sleeps[0] == pytest.approx(3.75)
    state.now += 100.0  # a long idle period needs no wait
    run_get(resp(200, json=OK))
    assert len(state.sleeps) == 1


def test_jitter_is_drawn_from_zero_to_setting(monkeypatch):
    seen = []

    def uniform(a, b):
        seen.append((a, b))
        return 0.5

    monkeypatch.setattr(http, "_uniform", uniform)
    run_get(resp(200, json=OK))
    run_get(resp(200, json=OK))
    assert seen == [(0.0, 1.0)]


def test_one_request_in_flight():
    active = {"now": 0, "max": 0}

    async def go():
        async def slow(request):
            active["now"] += 1
            active["max"] = max(active["max"], active["now"])
            await asyncio.sleep(0)
            active["now"] -= 1
            return httpx.Response(200, json=OK)

        async with mock_client(slow) as client:
            await asyncio.gather(*(http.get_json("leaguedashteamstats", {}, client=client) for _ in range(4)))

    asyncio.run(go())
    assert active["max"] == 1


def test_three_timeouts_open_breaker_and_fourth_call_sends_nothing(state):
    calls, exc = _calls(_timeout)
    assert isinstance(exc, ProviderTransientError) and len(calls) == 3
    assert http.nba_stats_breaker.is_open()
    calls, exc = _calls(resp(200, json=OK))
    assert isinstance(exc, ProviderTransientError) and "circuit open" in str(exc)
    assert calls == []


def test_breaker_reopens_after_cooldown_and_success_resets(monkeypatch):
    _calls(_timeout)
    assert http.nba_stats_breaker.is_open()
    # age the trip beyond the cooldown (the breaker reads the wall clock, not _monotonic)
    http.nba_stats_breaker._tripped_at -= http.nba_stats_breaker.cooldown + http.nba_stats_breaker.cooldown
    calls, exc = _calls(resp(200, json=OK))
    assert exc is None and len(calls) == 1
    assert http.nba_stats_breaker._failures == 0


def test_success_between_timeouts_resets_count():
    seq = iter([_timeout, _timeout, None, _timeout, _timeout, None])

    def handler(request):
        nxt = next(seq)
        if nxt is None:
            return httpx.Response(200, json=OK)
        return nxt(request)

    assert run_get(handler) == OK  # two timeouts then success: failures reset to 0
    assert http.nba_stats_breaker._failures == 0
    assert run_get(handler) == OK
    assert not http.nba_stats_breaker.is_open()


def test_throttle_and_client_errors_do_not_count_toward_breaker():
    for _ in range(5):
        _calls(resp(429))
        _calls(resp(400))
    assert not http.nba_stats_breaker.is_open()
    assert http.nba_stats_breaker._failures == 0


def test_403_is_a_block_signal_and_opens_the_breaker():
    """WR-01: three 403s in a row stop all calls, so a block is not hit once per queued unit."""
    for _ in range(3):
        calls, exc = _calls(resp(403))
        assert isinstance(exc, http.StatsNbaBlocked) and len(calls) == 1  # still never retried
    assert http.nba_stats_breaker.is_open()
    calls, exc = _calls(resp(200, json=OK))
    assert isinstance(exc, ProviderTransientError) and "circuit open" in str(exc)
    assert calls == []


def test_a_success_resets_the_403_count():
    _calls(resp(403))
    _calls(resp(403))
    assert run_get(resp(200, json=OK)) == OK
    _calls(resp(403))
    assert not http.nba_stats_breaker.is_open()


def test_slow_drip_body_hits_the_wall_clock_deadline(monkeypatch):
    """WR-02: a body that trickles never trips the per-chunk read timeout; the deadline must."""
    monkeypatch.setattr(settings, "nba_stats_connect_timeout_seconds", 0.05)
    monkeypatch.setattr(settings, "nba_stats_read_timeout_seconds", 0.05)  # deadline 0.15 s per attempt
    sent = []

    async def drip():
        for _ in range(500):  # each chunk is well inside the per-chunk read timeout
            await asyncio.sleep(0.02)
            sent.append(1)
            yield b" "

    attempts = []

    def handler(request):
        attempts.append(1)
        return httpx.Response(200, content=drip())

    calls, exc = _calls(handler)
    assert isinstance(exc, ProviderTransientError) and "timeout" in str(exc)
    assert len(attempts) == 3  # treated like a timeout: retried, then given up
    assert len(sent) < 60  # nowhere near the 500 chunks (10 s) the host wanted to take
    assert http.nba_stats_breaker.is_open()  # and it counts as a block signal


def test_attempt_deadline_stays_inside_the_job_lease(monkeypatch):
    assert http._attempt_deadline() == 50.0  # 10 + 2 x 20 with the default timeouts
    monkeypatch.setattr(settings, "nba_stats_read_timeout_seconds", 600.0)
    assert http._attempt_deadline() == http.REQUEST_DEADLINE_CAP
    worst = 3 * http.REQUEST_DEADLINE_CAP + sum(http.RETRY_DELAYS) + 3 * (
        settings.nba_stats_min_interval_seconds + settings.nba_stats_jitter_seconds)
    assert worst < settings.provider_job_lease_seconds


def test_default_is_disabled():
    assert Settings(_env_file=None).nba_stats_enabled is False
    # the code default is off; a developer's .env may opt in, so check the field default too
    assert Settings.model_fields["nba_stats_enabled"].default is False


def test_no_base_url_setting_and_validators():
    assert not [n for n in Settings.model_fields if n.startswith("nba_stats") and "url" in n]
    with pytest.raises(ValueError):
        Settings(_env_file=None, nba_stats_min_interval_seconds=0.5)
    with pytest.raises(ValueError):
        Settings(_env_file=None, nba_stats_jitter_seconds=6)
    with pytest.raises(ValueError):
        Settings(_env_file=None, nba_first_season=1999)
    # WR-03: the safety net cannot be configured away
    for name, bad in (("nba_stats_min_interval_seconds", float("inf")),
                      ("nba_stats_min_interval_seconds", float("nan")),
                      ("nba_stats_min_interval_seconds", 3600),
                      ("nba_stats_connect_timeout_seconds", 0), ("nba_stats_connect_timeout_seconds", -5),
                      ("nba_stats_read_timeout_seconds", float("inf")),
                      ("nba_stats_read_timeout_seconds", 3600), ("nba_stats_read_timeout_seconds", True),
                      ("nba_stats_breaker_failures", 0), ("nba_stats_breaker_failures", -1),
                      ("nba_stats_breaker_cooldown_seconds", 0), ("nba_stats_breaker_cooldown_seconds", -60),
                      ("nba_stats_breaker_cooldown_seconds", 5)):
        with pytest.raises(ValueError):
            Settings(_env_file=None, **{name: bad})
    defaults = Settings(_env_file=None)
    assert (defaults.nba_stats_breaker_failures, defaults.nba_stats_breaker_cooldown_seconds) == (3, 3600)
    assert (defaults.nba_stats_connect_timeout_seconds, defaults.nba_stats_read_timeout_seconds) == (10.0, 20.0)
    assert Settings(_env_file=None).nba_first_season == 2017
