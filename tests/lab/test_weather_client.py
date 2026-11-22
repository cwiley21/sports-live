"""Open-Meteo client and hour picker, offline (15-04 Task 1).

The client is exercised through httpx.MockTransport (no socket is ever opened) and the parser
against a hand-written payload in the real response shape. See tests/fixtures/open_meteo/NOTICE.md.
"""
import asyncio
import copy
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from src.lab import weather
from src.lab.weather import fetch_forecast, pick_hour, target_hour
from src.providers.base import ProviderTransientError

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "open_meteo" / "forecast_sample.json"
KICKOFF = datetime(2024, 9, 22, 17, 0, tzinfo=timezone.utc)
LAT, LON = 39.2780, -76.6227  # the lat/lon strings must never reach an error message


@pytest.fixture
def payload():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def run_fetch(handler, **kwargs):
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await fetch_forecast(client, LAT, LON, KICKOFF, label="BAL00", **kwargs)
    return asyncio.run(go())


# ---- pick_hour ---------------------------------------------------------------------------

def test_pick_hour_exact_hour(payload):
    got = pick_hour(payload, KICKOFF)
    assert got == {"forecast_for": datetime(2024, 9, 22, 17, 0, tzinfo=timezone.utc),
                   "temp_f": 68.9, "wind_mph": 11.5, "precip_prob": 40.0}
    assert got["forecast_for"].tzinfo is not None


def test_pick_hour_nearest_for_off_hour_kickoffs(payload):
    # 16:50 is nearest to 17:00; 17:20 too; 17:30 is a tie and goes to the later hour, 18:00.
    assert pick_hour(payload, KICKOFF - timedelta(minutes=10))["forecast_for"].hour == 17
    assert pick_hour(payload, KICKOFF + timedelta(minutes=20))["forecast_for"].hour == 17
    half = pick_hour(payload, KICKOFF + timedelta(minutes=30))
    assert half["forecast_for"].hour == 18
    assert half["forecast_for"] == target_hour(KICKOFF + timedelta(minutes=30))


def test_pick_hour_accepts_a_naive_kickoff_as_utc(payload):
    assert pick_hour(payload, KICKOFF.replace(tzinfo=None))["temp_f"] == 68.9


@pytest.mark.parametrize("name", ["temperature_2m", "wind_speed_10m", "precipitation_probability"])
def test_missing_variable_array_returns_none(payload, name):
    del payload["hourly"][name]
    assert pick_hour(payload, KICKOFF) is None


@pytest.mark.parametrize("name", ["temperature_2m", "wind_speed_10m", "precipitation_probability"])
def test_null_value_at_the_hour_returns_none_without_imputing(payload, name):
    payload["hourly"][name][17] = None
    assert pick_hour(payload, KICKOFF) is None
    assert pick_hour(payload, KICKOFF - timedelta(hours=1)) is not None  # other hours unaffected


def test_hour_absent_from_payload_returns_none(payload):
    assert pick_hour(payload, KICKOFF + timedelta(days=1)) is None
    payload["hourly"]["time"] = []
    assert pick_hour(payload, KICKOFF) is None


@pytest.mark.parametrize("bad", [{}, {"hourly": None}, {"hourly": []}, {"hourly": {"time": "x"}},
                                 [], None])
def test_malformed_payload_returns_none(bad):
    assert pick_hour(bad, KICKOFF) is None


@pytest.mark.parametrize("value", ["12", True, float("nan"), float("inf"), 1e9, -1e9])
def test_hostile_values_return_none(payload, value):
    p = copy.deepcopy(payload)
    p["hourly"]["wind_speed_10m"][17] = value
    assert pick_hour(p, KICKOFF) is None


def test_precip_probability_out_of_range_returns_none(payload):
    payload["hourly"]["precipitation_probability"][17] = 140
    assert pick_hour(payload, KICKOFF) is None


def test_short_value_array_returns_none(payload):
    payload["hourly"]["temperature_2m"] = payload["hourly"]["temperature_2m"][:10]
    assert pick_hour(payload, KICKOFF) is None


# ---- fetch_forecast ----------------------------------------------------------------------

def test_request_shape_forecast_and_historical(payload):
    seen = []

    def handler(request: httpx.Request):
        seen.append(request)
        return httpx.Response(200, json=payload)

    assert run_fetch(handler) == payload
    assert run_fetch(handler, historical=True) == payload
    live, hist = seen
    assert live.url.host == "api.open-meteo.com" and live.url.path == "/v1/forecast"
    assert hist.url.host == "historical-forecast-api.open-meteo.com"
    q = dict(live.url.params)
    assert q["hourly"] == "temperature_2m,wind_speed_10m,precipitation_probability"
    assert q["temperature_unit"] == "fahrenheit" and q["wind_speed_unit"] == "mph"
    assert q["timezone"] == "UTC"
    assert q["start_date"] == q["end_date"] == "2024-09-22"
    assert "api_key" not in q and "apikey" not in q  # no key is needed or sent


def test_429_becomes_transient_error():
    with pytest.raises(ProviderTransientError):
        run_fetch(lambda r: httpx.Response(429))


@pytest.mark.parametrize("code", [500, 502, 503])
def test_5xx_becomes_transient_error(code):
    with pytest.raises(ProviderTransientError):
        run_fetch(lambda r: httpx.Response(code))


def test_transport_failure_becomes_transient_error():
    def handler(request):
        raise httpx.ConnectError("boom", request=request)

    with pytest.raises(ProviderTransientError) as err:
        run_fetch(handler)
    assert "ConnectError" in str(err.value)


def test_timeout_becomes_transient_error():
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(ProviderTransientError):
        run_fetch(handler)


def test_404_becomes_value_error():
    with pytest.raises(ValueError) as err:
        run_fetch(lambda r: httpx.Response(404))
    assert not isinstance(err.value, ProviderTransientError)


def test_redirect_is_not_followed():
    calls = []

    def handler(request):
        calls.append(request.url.host)
        return httpx.Response(302, headers={"location": "https://evil.example/x"})

    with pytest.raises(ValueError):
        run_fetch(handler)
    assert calls == ["api.open-meteo.com"]  # the redirect target was never requested


@pytest.mark.parametrize("body", [b"not json", b"[1, 2]", b'"text"'])
def test_non_object_body_is_value_error(body):
    with pytest.raises(ValueError):
        run_fetch(lambda r: httpx.Response(200, content=body))


@pytest.mark.parametrize("handler", [
    lambda r: httpx.Response(429),
    lambda r: httpx.Response(404),
    lambda r: httpx.Response(200, content=b"not json"),
    lambda r: (_ for _ in ()).throw(httpx.ConnectError("boom", request=r)),
])
def test_error_text_has_no_url_or_coordinates(handler):
    with pytest.raises((ProviderTransientError, ValueError)) as err:
        run_fetch(handler)
    text = str(err.value)
    assert "BAL00" in text  # the label is carried
    for forbidden in ("http", "open-meteo", "39.27", "76.62", "latitude", "longitude"):
        assert forbidden not in text.lower()


def test_module_uses_only_forecast_endpoints_and_httpx():
    src = Path(weather.__file__).read_text(encoding="utf-8")
    for banned in ("import requests", "import urllib", "aiohttp", "reanalysis", "era5"):
        assert banned not in src
