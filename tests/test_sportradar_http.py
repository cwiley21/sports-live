"""Offline tests for the Sportradar HTTP layer (MockTransport only, fake key)."""
import asyncio
import logging
from pathlib import Path

import httpx
import pytest

from src.config.settings import settings
from src.core.resilience import redact_secrets
from src.jobs.registry import BudgetRefused
from src.providers.base import ProviderThrottled, ProviderTransientError
from src.providers.sportradar import http

FIX = Path(__file__).parent / "fixtures" / "sportradar"
KEY = "FAKE-SECRET-0123456789abcdef"
PATH = "seasons/2026/REG/teams/abc-123/statistics.json"


class Ctx:
    def __init__(self, log, refuse=False):
        self.log, self.refuse = log, refuse

    async def before_request(self, cost):
        self.log.append("reserve")
        if self.refuse:
            raise BudgetRefused(60)


@pytest.fixture(autouse=True)
def cfg(monkeypatch):
    monkeypatch.setattr(settings, "sportradar_api_key", KEY)
    monkeypatch.setattr(settings, "sportradar_base_url", "https://api.sportradar.com/nba")
    monkeypatch.setattr(settings, "sportradar_access_level", "trial")
    monkeypatch.setattr(settings, "sportradar_min_interval_seconds", 1.2)
    monkeypatch.setattr(http, "_last", None)


def call(handler, path=PATH, log=None, refuse=False):
    log = [] if log is None else log
    seen = []

    def wrapped(request):
        log.append("http")
        seen.append(request)
        return handler(request)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(wrapped)) as client:
            return await http.get_json(client, path, request_context=Ctx(log, refuse))

    try:
        return asyncio.run(go()), seen, log
    except Exception as exc:
        exc.seen, exc.log = seen, log
        raise


def resp(status, **kw):
    return lambda request: httpx.Response(status, **kw)


def test_header_only_key():
    out, seen, _ = call(resp(200, json={"ok": 1}))
    assert out == {"ok": 1}
    req = seen[0]
    assert req.headers["x-api-key"] == KEY
    assert req.headers["accept"] == "application/json"
    assert KEY not in str(req.url) and not req.url.query
    assert str(req.url) == f"https://api.sportradar.com/nba/trial/v8/en/{PATH}"


@pytest.mark.parametrize("status", [401, 403])
def test_auth_errors(status):
    body = (FIX / "403.html").read_text()
    with pytest.raises(http.SportradarAuthError) as ei:
        call(resp(status, text=body))
    msg = str(ei.value)
    assert msg.startswith(http.AUTH_REJECTED_PREFIX) and str(status) in msg
    assert KEY not in msg and "http" not in msg.lower().replace("(http", "")
    assert len(ei.value.seen) == 1


def test_429_quota_and_throttle():
    with pytest.raises(http.SportradarQuotaError):
        call(resp(429, content=(FIX / "429_quota.json").read_bytes()))
    with pytest.raises(ProviderThrottled):
        call(resp(429, content=(FIX / "429_throttled.json").read_bytes()))
    with pytest.raises(ProviderThrottled):
        call(resp(429, text="<html>slow down</html>"))


def test_404_names_path_only():
    with pytest.raises(ValueError) as ei:
        call(resp(404, text="nope"))
    assert PATH in str(ei.value) and KEY not in str(ei.value)


def test_5xx_transient():
    with pytest.raises(ProviderTransientError):
        call(resp(503, text="down"))


def test_transport_timeout_class_name_only():
    def boom(request):
        raise httpx.ReadTimeout("secret detail " + KEY, request=request)

    with pytest.raises(ProviderTransientError) as ei:
        call(boom)
    assert "ReadTimeout" in str(ei.value) and KEY not in str(ei.value)


def test_redirect_not_followed():
    with pytest.raises(ValueError, match="unexpected redirect") as ei:
        call(resp(302, headers={"location": "https://evil.example/x"}))
    assert len(ei.value.seen) == 1


def test_oversized_and_non_json():
    with pytest.raises(ValueError):
        call(resp(200, content=b"x" * 5_000_001))
    with pytest.raises(ValueError, match="unreadable"):
        call(resp(200, text="<html>not json</html>"))
    with pytest.raises(ValueError, match="unreadable"):
        call(resp(200, json=[1, 2]))


@pytest.mark.parametrize("bad", ["../x.json", "a/../b", "x.json?x=1", "a b", "a#b", "a\\b", "", "a%2fb"])
def test_path_validation(bad):
    with pytest.raises(ValueError):
        http.build_url(bad)


def test_missing_key_reserves_nothing(monkeypatch):
    for blank in (None, ""):
        monkeypatch.setattr(settings, "sportradar_api_key", blank)
        with pytest.raises(http.SportradarAuthError, match="no key configured") as ei:
            call(resp(200, json={}))
        assert ei.value.log == [] and ei.value.seen == []


def test_order_reserve_then_http():
    _, _, log = call(resp(200, json={}))
    assert log == ["reserve", "http"]


def test_budget_refusal_makes_no_request():
    with pytest.raises(BudgetRefused) as ei:
        call(resp(200, json={}), refuse=True)
    assert ei.value.log == ["reserve"]


def test_log_hygiene(caplog):
    caplog.set_level(logging.DEBUG)
    errors = []
    for status in (403, 500):
        with pytest.raises(Exception) as ei:
            call(resp(status, text=(FIX / "403.html").read_text()))
        errors.append(ei.value)
    for exc in errors:
        assert KEY not in str(exc) and KEY not in repr(exc)
        assert redact_secrets(str(exc)) == str(exc)
    assert KEY not in caplog.text


def test_spacing_fake_clock(monkeypatch):
    clock = {"t": 100.0}
    starts, sleeps = [], []

    async def fake_sleep(s):
        sleeps.append(s)
        clock["t"] += s

    monkeypatch.setattr(http, "_monotonic", lambda: clock["t"])
    monkeypatch.setattr(http, "_sleep", fake_sleep)

    def handler(request):
        starts.append(clock["t"])
        clock["t"] += 0.1
        return httpx.Response(200, json={})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            for _ in range(2):
                await http.get_json(client, PATH, request_context=Ctx([]))

    asyncio.run(go())
    assert len(sleeps) == 1
    assert starts[1] - starts[0] >= 1.2 - 1e-9


def test_lock_survives_repeated_loops():
    for _ in range(3):
        call(resp(200, json={}))


def test_403_rate_signals_are_not_key_rejections():
    """WR-07: only an explicit over-qps / over-rate / quota 403 is reclassified."""
    with pytest.raises(ProviderTransientError) as ei:
        call(resp(403, text="<h1>Developer Over Qps</h1>"))
    assert http.AUTH_REJECTED_PREFIX not in str(ei.value)
    with pytest.raises(ProviderTransientError):
        call(resp(403, text="", headers={"X-Mashery-Error-Code": "ERR_403_DEVELOPER_OVER_QPS"}))
    with pytest.raises(http.SportradarQuotaError):
        call(resp(403, text="<h1>Developer Over Rate</h1>"))
    with pytest.raises(http.SportradarQuotaError):
        call(resp(403, json={"message": "Monthly quota exceeded"}))
    for body in ("<h1>Developer Inactive</h1>", "<h1>Not Authorized</h1>", ""):
        with pytest.raises(http.SportradarAuthError):
            call(resp(403, text=body))


class _CountingStream(httpx.AsyncByteStream):
    def __init__(self, chunks):
        self.chunks, self.sent = chunks, 0

    async def __aiter__(self):
        for c in self.chunks:
            self.sent += 1
            yield c


def test_oversized_body_stops_reading_at_the_cap():
    """WR-09: the 5 MB cap is enforced while reading, not after the whole body is in memory."""
    stream = _CountingStream([b"x" * 1_000_000] * 50)  # 50 MB if fully read
    with pytest.raises(ValueError, match="too large"):
        call(lambda request: httpx.Response(200, stream=stream))
    assert stream.sent <= 6


def test_declared_oversize_reads_no_body():
    stream = _CountingStream([b"{}"])
    with pytest.raises(ValueError, match="too large"):
        call(lambda request: httpx.Response(200, headers={"content-length": "999999999"}, stream=stream))
    assert stream.sent == 0


def test_pooled_wrapper_streams_and_get_only_client_still_works():
    from src.core.upstream import _TimedClient

    async def go(make):
        async with httpx.AsyncClient(transport=httpx.MockTransport(
                lambda r: httpx.Response(200, json={"ok": 1}))) as raw:
            return await http.get_json(make(raw), PATH, request_context=Ctx([]))

    class GetOnly:
        def __init__(self, raw):
            self.raw = raw

        async def get(self, url, **kw):
            return await self.raw.get(url, **kw)

    assert hasattr(_TimedClient(None, 1.0), "stream")
    assert asyncio.run(go(lambda raw: _TimedClient(raw, 5.0))) == {"ok": 1}
    assert asyncio.run(go(GetOnly)) == {"ok": 1}
