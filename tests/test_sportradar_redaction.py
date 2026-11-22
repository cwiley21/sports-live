"""Phase 13: the configured Sportradar key is masked everywhere errors are shown."""

import logging

from src.config import settings
from src.core.resilience import redact_secrets
from src.providers.capabilities import _redact

FAKE_KEY = "FAKE-SECRET-0123456789abcdef"


def _no_key_fragment(text: str) -> bool:
    return not any(FAKE_KEY[i:i + 8] in text for i in range(len(FAKE_KEY) - 7))


def test_key_masked_in_plain_text(monkeypatch):
    monkeypatch.setattr(settings, "sportradar_api_key", FAKE_KEY)
    out = redact_secrets(f"boom {FAKE_KEY} end")
    assert _no_key_fragment(out)
    assert "boom" in out and "end" in out


def test_key_masked_in_header_text(monkeypatch):
    monkeypatch.setattr(settings, "sportradar_api_key", FAKE_KEY)
    out = redact_secrets(f"x-api-key: {FAKE_KEY}")
    assert _no_key_fragment(out)


def test_missing_or_short_key_is_noop(monkeypatch):
    for value in (None, "", "short"):
        monkeypatch.setattr(settings, "sportradar_api_key", value)
        assert redact_secrets("a short message with short inside") == "a short message with short inside"


def test_capability_redact_masks_key(monkeypatch):
    monkeypatch.setattr(settings, "sportradar_api_key", FAKE_KEY)
    out = _redact(RuntimeError(f"upstream said {FAKE_KEY} is bad"))
    assert _no_key_fragment(out)
    assert "RuntimeError" in out


def test_redaction_logs_nothing_with_key(monkeypatch, caplog):
    monkeypatch.setattr(settings, "sportradar_api_key", FAKE_KEY)
    with caplog.at_level(logging.DEBUG):
        redact_secrets(f"value {FAKE_KEY}")
        _redact(RuntimeError(FAKE_KEY))
    assert FAKE_KEY not in caplog.text
