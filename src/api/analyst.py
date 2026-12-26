"""Embedded Gemini Analyst API endpoints (strictly DB-only context, cached, budgeted)."""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timedelta
from typing import Any, Literal, Optional

import httpx
from cachetools import TTLCache
from fastapi import APIRouter, Body, Depends, HTTPException, Path, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import DateTime, bindparam, text
from sqlalchemy.orm import Session

import src.core.database as core_db
from src.core.database import get_db
from src.config import settings
from src.core.identity import resolve_request_user
from src.core.text_limits import COLUMN_LIMITS, clip
from src.jobs.budget import PersistedCounterBudget, _period_key, _seconds_to_period_end
from src.llm.advice import generate_structured_analysis, resolve_provider
from src.llm.context import (
    ASK_ANALYST_SYSTEM_PROMPT,
    GAME_ANALYST_SYSTEM_PROMPT,
    PROP_ANALYST_SYSTEM_PROMPT,
    build_game_analyst_context,
    build_prop_analyst_context,
)
from src.llm.gemini import GeminiError
from src.models import LLMAdviceCache
from src.utils.validation import validate_game_id_or_raise

logger = logging.getLogger("nfl_live.api.analyst")

router = APIRouter(prefix="/analyst", tags=["analyst"])

SportParam = Literal["nfl", "nba", "mlb"]

MAX_CACHE_JSON_CHARS = 1950
_COOLDOWN_CACHE: TTLCache = TTLCache(maxsize=1024, ttl=8)

_GAME_ANALYSIS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "lean_side": {"type": "string"},
        "spread_view": {"type": "string"},
        "total_view": {"type": "string"},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
        "key_edges": {"type": "array", "items": {"type": "string"}},
        "risk_flags": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"},
    },
    "required": [
        "lean_side",
        "spread_view",
        "total_view",
        "confidence",
        "key_edges",
        "risk_flags",
        "summary",
    ],
}

_PROP_ANALYSIS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "picks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "prop_id": {"type": "integer"},
                    "player_name": {"type": "string"},
                    "stat_type": {"type": "string"},
                    "line": {"type": "number"},
                    "direction": {"type": "string", "enum": ["OVER", "UNDER", "PASS"]},
                    "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                    "rationale": {"type": "string"},
                },
                "required": [
                    "prop_id",
                    "player_name",
                    "stat_type",
                    "line",
                    "direction",
                    "confidence",
                    "rationale",
                ],
            },
        },
        "summary": {"type": "string"},
    },
    "required": ["picks", "summary"],
}

_ASK_ANALYSIS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "answer": {"type": "string"},
        "cited_prop_ids": {"type": "array", "items": {"type": "integer"}},
        "cited_metrics": {"type": "array", "items": {"type": "string"}},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
    },
    "required": ["answer", "cited_prop_ids", "cited_metrics", "confidence"],
}


class PropAnalyzeRequest(BaseModel):
    player_prop_id: Optional[int] = Field(default=None, ge=1)


class AskAnalyzeRequest(BaseModel):
    sport: SportParam
    game_id: str = Field(..., min_length=1, max_length=40)
    prop_id: Optional[int] = Field(default=None, ge=1)
    question: str = Field(..., min_length=1, max_length=300)


class GameAnalysisOut(BaseModel):
    sport: str
    game_id: str
    lean_side: str
    spread_view: str
    total_view: str
    confidence: Literal["high", "medium", "low"]
    key_edges: list[str]
    risk_flags: list[str]
    summary: str
    data_status: dict[str, Any]
    provider: str
    cached: bool
    context_hash: str


class PropPickOut(BaseModel):
    prop_id: int
    player_name: str
    team: Optional[str] = None
    stat_type: str
    line: float
    direction: Literal["OVER", "UNDER", "PASS"]
    confidence: Literal["high", "medium", "low"]
    rationale: str


class PropsAnalysisOut(BaseModel):
    sport: str
    game_id: str
    picks: list[PropPickOut]
    summary: str
    data_status: dict[str, Any]
    provider: str
    cached: bool
    context_hash: str


class AskAnalysisOut(BaseModel):
    sport: str
    game_id: str
    question: str
    answer: str
    cited_prop_ids: list[int]
    cited_metrics: list[str]
    confidence: Literal["high", "medium", "low"]
    data_status: dict[str, Any]
    provider: str
    cached: bool
    context_hash: str


class CachedAnalystOut(BaseModel):
    sport: str
    game_id: str
    available: bool
    game: Optional[GameAnalysisOut] = None
    props: Optional[PropsAnalysisOut] = None
    data_status: dict[str, Any]
    context_hash: str


def _norm_conf(value: Any) -> Literal["high", "medium", "low"]:
    v = str(value or "low").strip().lower()
    if v in ("high", "medium", "low"):
        return v  # type: ignore[return-value]
    return "low"


def _norm_dir(value: Any) -> Literal["OVER", "UNDER", "PASS"]:
    v = str(value or "PASS").strip().upper()
    if v in ("OVER", "UNDER", "PASS"):
        return v  # type: ignore[return-value]
    return "PASS"


def _clean_str_list(items: Any, limit: int = 4, item_chars: int = 160) -> list[str]:
    if not isinstance(items, list):
        return []
    out: list[str] = []
    for item in items[:limit]:
        txt = str(item or "").strip()
        if txt:
            out.append(txt[:item_chars])
    return out


def compact_json_for_cache(data: dict[str, Any], max_chars: int = MAX_CACHE_JSON_CHARS) -> str:
    """Serialize structured output to JSON guaranteed <= max_chars (fits LLMAdviceCache.advice VARCHAR(2000))."""
    payload = dict(data)

    def _dump(obj: dict[str, Any]) -> str:
        return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)

    encoded = _dump(payload)
    if len(encoded) <= max_chars:
        return encoded

    # Trim narrative fields first while preserving structure
    for limit_sum, limit_edge, limit_rat in ((240, 90, 120), (140, 65, 80), (90, 45, 55)):
        if "summary" in payload and isinstance(payload["summary"], str):
            payload["summary"] = payload["summary"][:limit_sum]
        if "answer" in payload and isinstance(payload["answer"], str):
            payload["answer"] = payload["answer"][:limit_sum]
        for list_key in ("key_edges", "risk_flags", "cited_metrics"):
            if isinstance(payload.get(list_key), list):
                payload[list_key] = [str(x)[:limit_edge] for x in payload[list_key][:3]]
        if isinstance(payload.get("picks"), list):
            trimmed_picks = []
            for p in payload["picks"][:5]:
                if isinstance(p, dict):
                    pc = dict(p)
                    if isinstance(pc.get("rationale"), str):
                        pc["rationale"] = pc["rationale"][:limit_rat]
                    trimmed_picks.append(pc)
            payload["picks"] = trimmed_picks
        encoded = _dump(payload)
        if len(encoded) <= max_chars:
            return encoded

    # Drop extra picks if still over budget
    if isinstance(payload.get("picks"), list):
        while payload["picks"] and len(_dump(payload)) > max_chars:
            payload["picks"] = payload["picks"][:-1]
    encoded = _dump(payload)
    if len(encoded) <= max_chars:
        return encoded

    # Final minimal safe JSON fallback
    minimal = {"summary": str(payload.get("summary") or payload.get("answer") or "Analysis cached")[:400]}
    return _dump(minimal)[:max_chars]


def _check_cooldown(user_id: int, sport: str, game_id: str, key: str) -> None:
    ck = (user_id, sport, game_id, key)
    if ck in _COOLDOWN_CACHE:
        raise HTTPException(
            status_code=429,
            detail="Please wait a few seconds before requesting another analysis.",
            headers={"Retry-After": "8"},
        )


def _mark_cooldown(user_id: int, sport: str, game_id: str, key: str) -> None:
    _COOLDOWN_CACHE[(user_id, sport, game_id, key)] = True


async def reserve_llm_budget(user_id: int, *, provider_key: Optional[str] = None) -> None:
    """Enforce global and per-user daily LLM call caps atomically via provider_budget_ledger."""
    prov = provider_key or resolve_provider()
    now = datetime.utcnow()
    global_budget = PersistedCounterBudget(
        prov, lambda: settings.gemini_daily_call_cap, "day", purpose="global"
    )
    user_budget = PersistedCounterBudget(
        prov, lambda: settings.gemini_user_daily_cap, "day", purpose=f"user:{user_id}"
    )
    global_cap = global_budget.cap()
    user_cap = user_budget.cap()
    retry = _seconds_to_period_end("day", now)
    if global_cap is None or global_cap <= 0 or user_cap is None or user_cap <= 0:
        raise HTTPException(
            status_code=429,
            detail="Daily AI analyst limit reached. Try again later.",
            headers={"Retry-After": str(retry)},
        )

    key = _period_key("day", now)
    insert = text(
        "INSERT INTO provider_budget_ledger (provider, period_key, purpose, units_used, updated_at) "
        "VALUES (:p, :k, :u, 0, :now) ON CONFLICT (provider, period_key, purpose) DO NOTHING"
    ).bindparams(bindparam("now", type_=DateTime))
    update = text(
        "UPDATE provider_budget_ledger SET units_used = units_used + 1, updated_at = :now "
        "WHERE provider = :p AND period_key = :k AND purpose = :u AND units_used + 1 <= :cap"
    ).bindparams(bindparam("now", type_=DateTime))

    with core_db.SessionLocal() as ledger_db:
        for purpose in (f"user:{user_id}", "global"):
            ledger_db.execute(insert, {"p": prov, "k": key, "u": purpose, "now": now})
        u_res = ledger_db.execute(
            update, {"p": prov, "k": key, "u": f"user:{user_id}", "cap": user_cap, "now": now}
        )
        if u_res.rowcount != 1:
            ledger_db.rollback()
            raise HTTPException(
                status_code=429,
                detail="Daily AI analyst limit reached for your account. Try again tomorrow.",
                headers={"Retry-After": str(retry)},
            )
        g_res = ledger_db.execute(
            update, {"p": prov, "k": key, "u": "global", "cap": global_cap, "now": now}
        )
        if g_res.rowcount != 1:
            ledger_db.rollback()
            raise HTTPException(
                status_code=429,
                detail="Daily AI analyst capacity reached. Try again tomorrow.",
                headers={"Retry-After": str(retry)},
            )
        ledger_db.commit()


def _lookup_cache_row(
    db: Session,
    *,
    sport: str,
    game_id: str,
    prediction_type: str,
    pick: str,
    context_hash: str,
    now: datetime,
) -> Optional[tuple[dict[str, Any], dict[str, Any]]]:
    rows = (
        db.query(LLMAdviceCache)
        .filter(
            LLMAdviceCache.game_id == game_id,
            LLMAdviceCache.sport == sport,
            LLMAdviceCache.prediction_type == prediction_type,
            LLMAdviceCache.pick == pick,
            LLMAdviceCache.expires_at > now,
        )
        .order_by(LLMAdviceCache.created_at.desc(), LLMAdviceCache.id.desc())
        .all()
    )
    for row in rows:
        try:
            meta = json.loads(row.payload_json) if row.payload_json else {}
            if meta.get("context_hash") != context_hash:
                continue
            body = json.loads(row.advice)
            if isinstance(body, dict):
                return body, meta
        except Exception:
            continue
    return None


def _write_cache_row(
    db: Session,
    *,
    sport: str,
    game_id: str,
    prediction_type: str,
    pick: str,
    body: dict[str, Any],
    context_hash: str,
    provider: str,
    data_status: dict[str, Any],
    now: datetime,
) -> None:
    advice_json = compact_json_for_cache(body)
    meta_json = json.dumps(
        {
            "context_hash": context_hash,
            "provider": provider,
            "data_status": data_status,
        },
        separators=(",", ":"),
    )
    row = LLMAdviceCache(
        game_id=game_id,
        sport=sport,
        prediction_type=prediction_type,
        pick=pick,
        advice=clip(advice_json, COLUMN_LIMITS["llm_advice_cache.advice"]),
        payload_json=meta_json,
        created_at=now,
        expires_at=now + timedelta(seconds=settings.llm_advice_cache_ttl_seconds),
    )
    db.add(row)
    db.commit()


def _translate_llm_error(exc: Exception) -> HTTPException:
    if isinstance(exc, GeminiError):
        if exc.code == "gemini_unconfigured":
            return HTTPException(status_code=503, detail="Gemini API key is not configured.")
        if exc.code == "gemini_rate_limited":
            return HTTPException(status_code=503, detail="AI analyst is temporarily busy. Try again shortly.")
        return HTTPException(status_code=503, detail="AI analyst is temporarily unavailable.")
    if isinstance(exc, (httpx.HTTPError, ValueError)):
        return HTTPException(status_code=503, detail="AI analyst is temporarily unavailable.")
    return HTTPException(status_code=503, detail="AI analyst failed to generate a response.")


def _normalize_game_card(
    raw: dict[str, Any],
    *,
    sport: str,
    game_id: str,
    data_status: dict[str, Any],
    provider: str,
    cached: bool,
    context_hash: str,
) -> dict[str, Any]:
    return {
        "sport": sport,
        "game_id": game_id,
        "lean_side": str(raw.get("lean_side") or "unavailable").strip()[:40],
        "spread_view": str(raw.get("spread_view") or "unavailable").strip()[:220],
        "total_view": str(raw.get("total_view") or "unavailable").strip()[:220],
        "confidence": _norm_conf(raw.get("confidence")),
        "key_edges": _clean_str_list(raw.get("key_edges"), limit=4, item_chars=160),
        "risk_flags": _clean_str_list(raw.get("risk_flags"), limit=4, item_chars=160),
        "summary": str(raw.get("summary") or "unavailable").strip()[:500],
        "data_status": data_status,
        "provider": provider,
        "cached": cached,
        "context_hash": context_hash,
    }


def _verify_and_normalize_props(
    raw: dict[str, Any],
    valid_props: dict[int, dict[str, Any]],
    *,
    sport: str,
    game_id: str,
    data_status: dict[str, Any],
    provider: str,
    cached: bool,
    context_hash: str,
) -> dict[str, Any]:
    verified_picks: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    for item in raw.get("picks") or []:
        if not isinstance(item, dict):
            continue
        try:
            pid = int(item.get("prop_id"))
        except (TypeError, ValueError):
            continue
        if pid in seen_ids or pid not in valid_props:
            continue
        expected = valid_props[pid]
        stat_type = str(item.get("stat_type") or "").strip()
        if stat_type != expected["stat_type"]:
            continue
        seen_ids.add(pid)
        verified_picks.append(
            {
                "prop_id": pid,
                "player_name": expected["player_name"],
                "team": expected.get("team"),
                "stat_type": expected["stat_type"],
                "line": expected["line"],
                "direction": _norm_dir(item.get("direction")),
                "confidence": _norm_conf(item.get("confidence")),
                "rationale": str(item.get("rationale") or "").strip()[:260],
            }
        )
        if len(verified_picks) >= 5:
            break

    return {
        "sport": sport,
        "game_id": game_id,
        "picks": verified_picks,
        "summary": str(raw.get("summary") or "unavailable").strip()[:450],
        "data_status": data_status,
        "provider": provider,
        "cached": cached,
        "context_hash": context_hash,
    }


@router.get("/games/{sport}/{game_id}/cached", response_model=CachedAnalystOut)
def get_cached_game_analysis(
    response: Response,
    sport: SportParam,
    game_id: str = Path(..., min_length=1, max_length=40),
    db: Session = Depends(get_db),
):
    """Public-safe read-only cache lookup for game + prop analyst cards (zero LLM spend)."""
    gid = validate_game_id_or_raise(game_id)
    response.headers["Cache-Control"] = "public, max-age=30"
    now = datetime.utcnow()

    game_ctx = build_game_analyst_context(db, sport, gid)
    prop_ctx = build_prop_analyst_context(db, sport, gid, limit=8)

    cached_game = _lookup_cache_row(
        db,
        sport=sport,
        game_id=gid,
        prediction_type="analyst_game",
        pick="GAME",
        context_hash=game_ctx["context_hash"],
        now=now,
    )
    cached_props = _lookup_cache_row(
        db,
        sport=sport,
        game_id=gid,
        prediction_type="analyst_props",
        pick="TOP_PROPS",
        context_hash=prop_ctx["context_hash"],
        now=now,
    )

    game_out = None
    if cached_game is not None:
        body, meta = cached_game
        game_out = _normalize_game_card(
            body,
            sport=sport,
            game_id=gid,
            data_status=meta.get("data_status") or game_ctx["data_status"],
            provider=str(meta.get("provider") or "gemini"),
            cached=True,
            context_hash=game_ctx["context_hash"],
        )

    props_out = None
    if cached_props is not None:
        body, meta = cached_props
        props_out = _verify_and_normalize_props(
            body,
            prop_ctx["valid_props"],
            sport=sport,
            game_id=gid,
            data_status=meta.get("data_status") or prop_ctx["data_status"],
            provider=str(meta.get("provider") or "gemini"),
            cached=True,
            context_hash=prop_ctx["context_hash"],
        )

    return {
        "sport": sport,
        "game_id": gid,
        "available": game_out is not None or props_out is not None,
        "game": game_out,
        "props": props_out,
        "data_status": game_ctx["data_status"],
        "context_hash": game_ctx["context_hash"],
    }


@router.post("/games/{sport}/{game_id}", response_model=GameAnalysisOut)
async def analyze_game(
    request: Request,
    sport: SportParam,
    game_id: str = Path(..., min_length=1, max_length=40),
    db: Session = Depends(get_db),
):
    """Generate or serve cached structured game prediction card (authenticated + budgeted)."""
    user = resolve_request_user(db, request)
    gid = validate_game_id_or_raise(game_id)
    now = datetime.utcnow()

    ctx = build_game_analyst_context(db, sport, gid)
    hit = _lookup_cache_row(
        db,
        sport=sport,
        game_id=gid,
        prediction_type="analyst_game",
        pick="GAME",
        context_hash=ctx["context_hash"],
        now=now,
    )
    if hit is not None:
        body, meta = hit
        return _normalize_game_card(
            body,
            sport=sport,
            game_id=gid,
            data_status=meta.get("data_status") or ctx["data_status"],
            provider=str(meta.get("provider") or "gemini"),
            cached=True,
            context_hash=ctx["context_hash"],
        )

    _check_cooldown(user.id, sport, gid, "game")
    await reserve_llm_budget(user.id)
    _mark_cooldown(user.id, sport, gid, "game")

    prompt_ctx = {k: v for k, v in ctx.items() if k != "context_hash"}
    user_prompt = (
        f"Grounded DB context JSON:\n{json.dumps(prompt_ctx, separators=(',', ':'), default=str)}\n\n"
        "Produce the structured game prediction card."
    )

    db.rollback()
    try:
        raw, provider = await generate_structured_analysis(
            system_instruction=GAME_ANALYST_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            response_schema=_GAME_ANALYSIS_SCHEMA,
            temperature=0.2,
            max_output_tokens=700,
        )
    except Exception as exc:
        logger.warning("Analyst game generation failed (%s %s): %s", sport, gid, type(exc).__name__)
        raise _translate_llm_error(exc) from None

    normalized = _normalize_game_card(
        raw,
        sport=sport,
        game_id=gid,
        data_status=ctx["data_status"],
        provider=provider,
        cached=False,
        context_hash=ctx["context_hash"],
    )
    cache_body = {
        k: normalized[k]
        for k in ("lean_side", "spread_view", "total_view", "confidence", "key_edges", "risk_flags", "summary")
    }
    _write_cache_row(
        db,
        sport=sport,
        game_id=gid,
        prediction_type="analyst_game",
        pick="GAME",
        body=cache_body,
        context_hash=ctx["context_hash"],
        provider=provider,
        data_status=ctx["data_status"],
        now=now,
    )
    return normalized


@router.post("/props/{sport}/{game_id}", response_model=PropsAnalysisOut)
async def analyze_props(
    request: Request,
    sport: SportParam,
    game_id: str = Path(..., min_length=1, max_length=40),
    body: PropAnalyzeRequest = Body(default_factory=PropAnalyzeRequest),
    db: Session = Depends(get_db),
):
    """Evaluate stored player props for one game (authenticated + budgeted + post-verified)."""
    user = resolve_request_user(db, request)
    gid = validate_game_id_or_raise(game_id)
    now = datetime.utcnow()

    ctx = build_prop_analyst_context(db, sport, gid, player_prop_id=body.player_prop_id, limit=8)
    if body.player_prop_id is not None and not ctx["props"]:
        raise HTTPException(status_code=404, detail="Player prop not found")
    if not ctx["props"]:
        return {
            "sport": sport,
            "game_id": gid,
            "picks": [],
            "summary": "No stored player props available for this game.",
            "data_status": ctx["data_status"],
            "provider": "none",
            "cached": False,
            "context_hash": ctx["context_hash"],
        }

    pick_key = f"PROP:{body.player_prop_id}" if body.player_prop_id is not None else "TOP_PROPS"
    hit = _lookup_cache_row(
        db,
        sport=sport,
        game_id=gid,
        prediction_type="analyst_props",
        pick=pick_key,
        context_hash=ctx["context_hash"],
        now=now,
    )
    if hit is not None:
        cached_body, meta = hit
        return _verify_and_normalize_props(
            cached_body,
            ctx["valid_props"],
            sport=sport,
            game_id=gid,
            data_status=meta.get("data_status") or ctx["data_status"],
            provider=str(meta.get("provider") or "gemini"),
            cached=True,
            context_hash=ctx["context_hash"],
        )

    _check_cooldown(user.id, sport, gid, pick_key)
    await reserve_llm_budget(user.id)
    _mark_cooldown(user.id, sport, gid, pick_key)

    prompt_ctx = {k: v for k, v in ctx.items() if k not in ("context_hash", "valid_props")}
    user_prompt = (
        f"Grounded DB prop context JSON:\n{json.dumps(prompt_ctx, separators=(',', ':'), default=str)}\n\n"
        "Evaluate the top 3-5 stored props (or the requested prop) strictly from this data."
    )

    db.rollback()
    try:
        raw, provider = await generate_structured_analysis(
            system_instruction=PROP_ANALYST_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            response_schema=_PROP_ANALYSIS_SCHEMA,
            temperature=0.2,
            max_output_tokens=700,
        )
    except Exception as exc:
        logger.warning("Analyst prop generation failed (%s %s): %s", sport, gid, type(exc).__name__)
        raise _translate_llm_error(exc) from None

    verified = _verify_and_normalize_props(
        raw,
        ctx["valid_props"],
        sport=sport,
        game_id=gid,
        data_status=ctx["data_status"],
        provider=provider,
        cached=False,
        context_hash=ctx["context_hash"],
    )
    cache_body = {"picks": verified["picks"], "summary": verified["summary"]}
    _write_cache_row(
        db,
        sport=sport,
        game_id=gid,
        prediction_type="analyst_props",
        pick=pick_key,
        body=cache_body,
        context_hash=ctx["context_hash"],
        provider=provider,
        data_status=ctx["data_status"],
        now=now,
    )
    return verified


@router.post("/ask", response_model=AskAnalysisOut)
async def ask_analyst(
    request: Request,
    body: AskAnalyzeRequest,
    db: Session = Depends(get_db),
):
    """Single-turn guided Q&A scoped strictly to one game (+ optional prop_id)."""
    user = resolve_request_user(db, request)
    gid = validate_game_id_or_raise(body.game_id)
    question = " ".join(body.question.strip().split())
    if not question:
        raise HTTPException(status_code=422, detail="Question cannot be blank")
    if len(question) > 300:
        raise HTTPException(status_code=422, detail="Question must be 300 characters or fewer")

    now = datetime.utcnow()
    ctx = build_prop_analyst_context(db, body.sport, gid, player_prop_id=body.prop_id, limit=6)
    if body.prop_id is not None and not ctx["props"]:
        raise HTTPException(status_code=404, detail="Player prop not found")

    q_hash = hashlib.sha256(f"{body.prop_id or ''}:{question.lower()}".encode("utf-8")).hexdigest()[:16]
    pick_key = f"Q:{q_hash}"

    hit = _lookup_cache_row(
        db,
        sport=body.sport,
        game_id=gid,
        prediction_type="analyst_ask",
        pick=pick_key,
        context_hash=ctx["context_hash"],
        now=now,
    )
    if hit is not None:
        cached_body, meta = hit
        valid_ids = ctx["valid_props"]
        cited_ids = [
            int(pid)
            for pid in (cached_body.get("cited_prop_ids") or [])
            if isinstance(pid, int) and pid in valid_ids
        ]
        return {
            "sport": body.sport,
            "game_id": gid,
            "question": question,
            "answer": str(cached_body.get("answer") or "unavailable"),
            "cited_prop_ids": cited_ids,
            "cited_metrics": _clean_str_list(cached_body.get("cited_metrics"), limit=6, item_chars=80),
            "confidence": _norm_conf(cached_body.get("confidence")),
            "data_status": meta.get("data_status") or ctx["data_status"],
            "provider": str(meta.get("provider") or "gemini"),
            "cached": True,
            "context_hash": ctx["context_hash"],
        }

    _check_cooldown(user.id, body.sport, gid, pick_key)
    await reserve_llm_budget(user.id)
    _mark_cooldown(user.id, body.sport, gid, pick_key)

    prompt_ctx = {k: v for k, v in ctx.items() if k not in ("context_hash", "valid_props")}
    user_prompt = (
        f"Grounded DB context JSON:\n{json.dumps(prompt_ctx, separators=(',', ':'), default=str)}\n\n"
        f"User question: {question}"
    )

    db.rollback()
    try:
        raw, provider = await generate_structured_analysis(
            system_instruction=ASK_ANALYST_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            response_schema=_ASK_ANALYSIS_SCHEMA,
            temperature=0.2,
            max_output_tokens=500,
        )
    except Exception as exc:
        logger.warning("Analyst ask failed (%s %s): %s", body.sport, gid, type(exc).__name__)
        raise _translate_llm_error(exc) from None

    valid_ids = ctx["valid_props"]
    cited_ids: list[int] = []
    for raw_id in raw.get("cited_prop_ids") or []:
        try:
            pid = int(raw_id)
        except (TypeError, ValueError):
            continue
        if pid in valid_ids and pid not in cited_ids:
            cited_ids.append(pid)

    result = {
        "sport": body.sport,
        "game_id": gid,
        "question": question,
        "answer": str(raw.get("answer") or "unavailable").strip()[:500],
        "cited_prop_ids": cited_ids,
        "cited_metrics": _clean_str_list(raw.get("cited_metrics"), limit=6, item_chars=80),
        "confidence": _norm_conf(raw.get("confidence")),
        "data_status": ctx["data_status"],
        "provider": provider,
        "cached": False,
        "context_hash": ctx["context_hash"],
    }
    cache_body = {
        k: result[k] for k in ("answer", "cited_prop_ids", "cited_metrics", "confidence")
    }
    _write_cache_row(
        db,
        sport=body.sport,
        game_id=gid,
        prediction_type="analyst_ask",
        pick=pick_key,
        body=cache_body,
        context_hash=ctx["context_hash"],
        provider=provider,
        data_status=ctx["data_status"],
        now=now,
    )
    return result
