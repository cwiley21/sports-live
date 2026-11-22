"""Header-credential redaction (Phase 13 providers) and per-provider breaker independence."""
import logging

import pytest

from src.core import resilience
from src.core.resilience import (
    CircuitBreaker,
    espn_circuit_breaker,
    odds_circuit_breaker,
    redact_secrets,
)
from src.data.live_quotes import live_odds_breaker
from src.ingest.espn_client import ingest_circuit_breaker


def test_header_credentials_masked():
    for line, secret in [
        ("Authorization: Basic dXNlcjpwYXNz", "dXNlcjpwYXNz"),
        ("authorization=tok-abc-9912", "tok-abc-9912"),
        ("X-Api-Key: SUPERsecret42 ok", "SUPERsecret42"),
        ("api-key: hunter2hunter2", "hunter2hunter2"),
        ("x-auth-token: zzz999", "zzz999"),
    ]:
        out = redact_secrets(f"upstream failed; {line}")
        assert secret not in out, line
        assert "***" in out
    # only the value is replaced; the header name and surrounding text survive
    out = redact_secrets("req Authorization: Bearer abc, next=1")
    assert out.startswith("req Authorization: ***")
    assert out.endswith(", next=1")


def test_bearer_token_masked():
    out = redact_secrets("HTTPStatusError 401 (Authorization: Bearer abc123SECRET)")
    assert "abc123SECRET" not in out
    assert "Bearer abc123SECRET" not in out
    bare = redact_secrets("sent Bearer abc123SECRET to host")
    assert "abc123SECRET" not in bare and bare.endswith("to host")
    basic = redact_secrets("sent Basic dXNlcjpwYXNzd29yZA== to host")
    assert "dXNlcjpwYXNzd29yZA" not in basic


def test_plain_words_not_masked():
    text = "Basic information about the Bearer of this message: key players"
    assert redact_secrets(text) == text


def test_existing_redaction_unchanged(monkeypatch):
    monkeypatch.setattr(resilience.settings, "odds_api_key", "ODDSKEY-777")
    assert redact_secrets("GET /x?apiKey=abc&y=1") == "GET /x?apiKey=***&y=1"
    assert redact_secrets("token=zzz secret=q") == "token=*** secret=***"
    assert "ODDSKEY-777" not in redact_secrets("failed with ODDSKEY-777 inside")
    assert redact_secrets("plain text") == "plain text"


def test_httpx_log_filter_applies_header_masks():
    record = logging.LogRecord(
        "httpx", logging.INFO, __file__, 1, "sent Authorization: Bearer abc123SECRET", None, None
    )
    assert resilience._RedactSecretsFilter().filter(record)
    assert "abc123SECRET" not in record.getMessage()


@pytest.fixture
def restore_breakers():
    breakers = [espn_circuit_breaker, odds_circuit_breaker, ingest_circuit_breaker, live_odds_breaker]
    saved = [(b, b._failures, b._tripped_at) for b in breakers]
    yield
    for b, failures, tripped in saved:
        b._failures, b._tripped_at = failures, tripped


def test_breakers_are_independent(restore_breakers):
    singles = [espn_circuit_breaker, odds_circuit_breaker, ingest_circuit_breaker, live_odds_breaker]
    assert len({id(b) for b in singles}) == 4
    for tripped in singles:
        for b in singles:
            b.record_success()
        for _ in range(tripped.failure_threshold):
            tripped.record_failure()
        assert tripped.is_open()
        assert [b.name for b in singles if b is not tripped and b.is_open()] == []


def test_live_breaker_distinct_from_odds_breaker(restore_breakers):
    odds_circuit_breaker.record_success()
    live_odds_breaker.record_success()
    for _ in range(live_odds_breaker.failure_threshold):
        live_odds_breaker.record_failure()
    assert live_odds_breaker.is_open()
    assert not odds_circuit_breaker.is_open()


def test_new_provider_breaker_is_independent(restore_breakers):
    fresh = CircuitBreaker("new_provider", 2, 60)
    for _ in range(2):
        fresh.record_failure()
    assert fresh.is_open()
    other = CircuitBreaker("other_provider", 2, 60)
    assert not other.is_open()


def test_signed_release_asset_query_is_masked():
    """LO-05: GitHub release-asset redirects carry sig= and jwt= (and X-Amz-*) query values."""
    url = ("HTTP Request: GET https://release-assets.githubusercontent.com/github-production-release-asset/1/2"
           "?sp=r&sv=2018-11-09&sig=AbC%2Bsecret&jwt=eyJhbGciOi.payload.sign&X-Amz-Signature=deadbeef"
           "&X-Amz-Credential=AKIA/2026 \"HTTP/1.1 200 OK\"")
    out = redact_secrets(url)
    for secret in ("AbC%2Bsecret", "eyJhbGciOi", "deadbeef", "AKIA/2026"):
        assert secret not in out
    assert "sig=***" in out and "jwt=***" in out and "sp=r" in out
