"""LLM advice and structured analyst provider router (Gemini REST or local Ollama)."""

import asyncio
import json
import re
from typing import Any, Literal

import httpx

from src.config import settings
from src.llm import gemini

SYSTEM_PROMPT = """\
You are a sharp, concise sports betting analyst inside a prediction game app.
Given a structured matchup payload, deliver a focused 3-4 sentence analysis of the user's pick.

Cover these points in order:
1. Key edge or concern for the pick (reference specific numbers)
2. Recent form trend for the relevant team(s)
3. Odds value — is the line fair, juicy, or a trap?
4. One-line verdict

Rules:
- Be direct. No hedging, no disclaimers.
- Cite numbers from the payload (record, differential, odds).
- Never fabricate stats not in the payload.
- Keep total response under 100 words.
"""

_FENCE_RE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)


def has_gemini_key() -> bool:
    key = settings.gemini_api_key
    return bool(key and key.get_secret_value().strip())


def resolve_provider() -> Literal["gemini", "ollama"]:
    """Choose active LLM provider from settings.llm_provider (`auto|gemini|ollama`)."""
    pref = (settings.llm_provider or "auto").strip().lower()
    if pref == "gemini":
        return "gemini"
    if pref == "ollama":
        return "ollama"
    return "gemini" if has_gemini_key() else "ollama"


def get_advice(payload: dict, base_url: str, model: str) -> str:
    """Synchronous call to Ollama /api/chat. Returns the advice string.

    Called via asyncio.to_thread() from FastAPI so it doesn't block the loop.
    """
    pick = payload.get("user_pick", {})
    user_msg = (
        f"Matchup data:\n{json.dumps(payload, separators=(',', ':'))}\n\n"
        f"Analyze this pick: {pick.get('type')} → {pick.get('pick')} "
        f"at {pick.get('odds') or 'N/A odds'}, "
        f"wagering ${pick.get('wager', 0):.2f} to win ${pick.get('to_win') or 0:.2f}."
    )

    body = {
        "model": model,
        "stream": False,
        "options": {"num_predict": 200, "temperature": 0.4},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_msg},
        ],
    }

    with httpx.Client(timeout=60.0) as client:
        response = client.post(f"{base_url}/api/chat", json=body)
        response.raise_for_status()
        data = response.json()

    return data["message"]["content"].strip()


def _ollama_structured(
    system_instruction: str,
    user_prompt: str,
    base_url: str,
    model: str,
    temperature: float = 0.2,
    max_output_tokens: int = 700,
) -> dict[str, Any]:
    body = {
        "model": model,
        "stream": False,
        "format": "json",
        "options": {"num_predict": max_output_tokens, "temperature": temperature},
        "messages": [
            {"role": "system", "content": system_instruction},
            {"role": "user", "content": user_prompt},
        ],
    }
    with httpx.Client(timeout=60.0) as client:
        response = client.post(f"{base_url}/api/chat", json=body)
        response.raise_for_status()
        data = response.json()
    raw = str(data["message"]["content"]).strip()
    match = _FENCE_RE.match(raw)
    if match:
        raw = match.group(1).strip()
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise ValueError("Ollama JSON output must be an object")
    return parsed


async def generate_legacy_advice(payload: dict) -> tuple[str, str]:
    """Generate legacy plain-text advice using the configured provider."""
    provider = resolve_provider()
    if provider == "gemini":
        pick = payload.get("user_pick", {})
        user_msg = (
            f"Matchup data:\n{json.dumps(payload, separators=(',', ':'))}\n\n"
            f"Analyze this pick: {pick.get('type')} → {pick.get('pick')} "
            f"at {pick.get('odds') or 'N/A odds'}, "
            f"wagering ${pick.get('wager', 0):.2f} to win ${pick.get('to_win') or 0:.2f}."
        )
        text = await gemini.generate_content(
            system_instruction=SYSTEM_PROMPT,
            user_prompt=user_msg,
            response_mime_type="text/plain",
            temperature=0.3,
            max_output_tokens=250,
        )
        return str(text).strip(), "gemini"

    text = await asyncio.to_thread(get_advice, payload, settings.ollama_base_url, settings.ollama_model)
    return text, "ollama"


async def generate_structured_analysis(
    *,
    system_instruction: str,
    user_prompt: str,
    response_schema: dict[str, Any],
    temperature: float = 0.2,
    max_output_tokens: int = 700,
) -> tuple[dict[str, Any], str]:
    """Route structured JSON analyst generation to Gemini or Ollama."""
    provider = resolve_provider()
    if provider == "gemini":
        result = await gemini.generate_content(
            system_instruction=system_instruction,
            user_prompt=user_prompt,
            response_schema=response_schema,
            response_mime_type="application/json",
            temperature=temperature,
            max_output_tokens=max_output_tokens,
        )
        return result, "gemini"

    result = await asyncio.to_thread(
        _ollama_structured,
        system_instruction,
        user_prompt,
        settings.ollama_base_url,
        settings.ollama_model,
        temperature,
        max_output_tokens,
    )
    return result, "ollama"
