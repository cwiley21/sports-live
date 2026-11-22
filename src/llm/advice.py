"""LLM advice module — calls a local Ollama instance via its REST API.

No external API key required. Ollama must be running locally:
  https://ollama.com  →  ollama run llama3.2

Endpoint used: POST {base_url}/api/chat  (streaming=false)
"""

import json
import httpx
from typing import Optional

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


def get_advice(payload: dict, base_url: str, model: str) -> str:
    """Synchronous call to Ollama /api/chat. Returns the advice string.

    Called via asyncio.to_thread() from FastAPI so it doesn't block the loop.

    Args:
        payload:  The compact matchup JSON built by build_matchup_payload().
        base_url: Ollama base URL, e.g. "http://localhost:11434".
        model:    Ollama model name, e.g. "llama3.2", "gemma3", "mistral".
    """
    pick = payload.get("user_pick", {})
    user_msg = (
        f"Matchup data:\n{json.dumps(payload, separators=(",", ":"))}\n\n"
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
