"""Zero-dependency async Gemini REST client using existing httpx."""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Optional

import httpx

from src.config import settings

logger = logging.getLogger("nfl_live.llm.gemini")

_GEMINI_ENDPOINT_TEMPLATE = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
_MODEL_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")
_FENCE_RE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)


class GeminiError(RuntimeError):
    """Safe error raised when a Gemini REST call fails or returns invalid output."""

    def __init__(self, message: str, *, code: str = "gemini_error", status_code: Optional[int] = None):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def _redact_key(text: str, api_key: Optional[str]) -> str:
    if not text:
        return ""
    out = re.sub(r"(?i)(x-goog-api-key\s*[:=]\s*)[^\r\n,;\"']+", r"\1***", text)
    if api_key:
        out = out.replace(api_key, "***")
    return out


def _resolve_api_key(override: Optional[str] = None) -> str:
    if override is not None:
        key = override.strip()
    elif settings.gemini_api_key is not None:
        key = settings.gemini_api_key.get_secret_value().strip()
    else:
        key = ""
    if not key:
        raise GeminiError("Gemini API key is not configured", code="gemini_unconfigured")
    return key


def _resolve_model(override: Optional[str] = None) -> str:
    model = (override or settings.gemini_model or "gemini-2.5-flash").strip()
    if not _MODEL_RE.match(model):
        raise GeminiError("Invalid Gemini model name", code="gemini_invalid_model")
    return model


def _extract_text(data: dict[str, Any]) -> str:
    candidates = data.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise GeminiError("Gemini returned no candidates", code="gemini_empty")
    content = candidates[0].get("content") if isinstance(candidates[0], dict) else None
    parts = content.get("parts") if isinstance(content, dict) else None
    if not isinstance(parts, list):
        raise GeminiError("Gemini response missing content parts", code="gemini_empty")
    texts = [str(p["text"]) for p in parts if isinstance(p, dict) and isinstance(p.get("text"), str)]
    joined = "\n".join(texts).strip()
    if not joined:
        raise GeminiError("Gemini returned empty text", code="gemini_empty")
    return joined


def _parse_json_text(raw_text: str) -> dict[str, Any]:
    cleaned = raw_text.strip()
    match = _FENCE_RE.match(cleaned)
    if match:
        cleaned = match.group(1).strip()
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise GeminiError(f"Gemini returned invalid JSON ({exc.msg})", code="gemini_invalid_json") from None
    if not isinstance(parsed, dict):
        raise GeminiError("Gemini JSON output must be an object", code="gemini_invalid_json")
    return parsed


async def generate_content(
    *,
    system_instruction: str,
    user_prompt: str,
    response_schema: Optional[dict[str, Any]] = None,
    response_mime_type: str = "application/json",
    temperature: float = 0.2,
    max_output_tokens: int = 700,
    api_key: Optional[str] = None,
    model: Optional[str] = None,
    timeout: Optional[float] = None,
) -> Any:
    """Call Gemini v1beta generateContent and return parsed JSON (dict) or plain text."""
    resolved_key = _resolve_api_key(api_key)
    resolved_model = _resolve_model(model)
    resolved_timeout = float(timeout if timeout is not None else settings.gemini_timeout_seconds)
    url = _GEMINI_ENDPOINT_TEMPLATE.format(model=resolved_model)

    generation_config: dict[str, Any] = {
        "temperature": temperature,
        "maxOutputTokens": max_output_tokens,
        "responseMimeType": response_mime_type,
    }
    if response_schema is not None and response_mime_type == "application/json":
        generation_config["responseSchema"] = response_schema

    body = {
        "systemInstruction": {"parts": [{"text": system_instruction}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": generation_config,
    }
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": resolved_key,
    }

    try:
        async with httpx.AsyncClient(timeout=resolved_timeout) as client:
            resp = await client.post(url, headers=headers, json=body)
    except httpx.TimeoutException:
        logger.warning("Gemini request timed out after %.1fs (model=%s)", resolved_timeout, resolved_model)
        raise GeminiError("Gemini request timed out", code="gemini_timeout") from None
    except httpx.HTTPError as exc:
        safe_msg = _redact_key(f"{type(exc).__name__}: {exc}", resolved_key)
        logger.warning("Gemini transport error (model=%s): %s", resolved_model, safe_msg)
        raise GeminiError("Gemini transport error", code="gemini_transport") from None

    if resp.status_code >= 400:
        err_msg = ""
        try:
            err_body = resp.json()
            if isinstance(err_body, dict) and isinstance(err_body.get("error"), dict):
                err_msg = str(err_body["error"].get("message") or "")
        except Exception:
            err_msg = ""
        safe_detail = _redact_key(err_msg[:200], resolved_key)
        logger.warning(
            "Gemini API HTTP %s (model=%s): %s",
            resp.status_code,
            resolved_model,
            safe_detail or "upstream error",
        )
        code = "gemini_rate_limited" if resp.status_code == 429 else "gemini_http_error"
        raise GeminiError(
            f"Gemini API returned HTTP {resp.status_code}",
            code=code,
            status_code=resp.status_code,
        )

    try:
        payload = resp.json()
    except ValueError:
        raise GeminiError("Gemini returned non-JSON HTTP body", code="gemini_invalid_json") from None

    if not isinstance(payload, dict):
        raise GeminiError("Gemini returned unexpected payload shape", code="gemini_invalid_json")

    raw_text = _extract_text(payload)
    if response_mime_type == "application/json":
        return _parse_json_text(raw_text)
    return raw_text
