"""Public read route behind the Analytics tab: published model predictions for one game (D-16, D-17, D-18).

GET /analytics/nfl/games/{espn_game_id}/models

The path id is the ESPN game id (what the frontend knows). `live_predictions.game_id` is the NFLVERSE id
(decision 4), so the route first resolves `NflverseGame.espn == espn_game_id`. When there is no nflverse match
(preseason games and the few unmatched postseason games) the answer is HTTP 200 `{"state": "no_model_yet",
"models": []}` (decision 5 = A; D-18: the tab always renders, never a 404).

States
------
no_model_yet  no active publication, or no nflverse match for this ESPN game
pending       models are published but none has a live prediction for this game yet (this includes the wait for
              fresh odds before the T-20 cutoff): every published model is listed with `label` and `track` filled
              and every per-game field null
ok            at least one published model has a live prediction for this game

Only a fixed field set leaves this module: never the stored feature values, fit numbers, recipe internals or any
restricted-source value (T-15-49). DB-only: no provider call and no fitting.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Path, Query, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from src.config.settings import settings
from src.core.database import get_db
from src.lab import live, nfl_slate
from src.lab import publish as publishing
from src.lab.defaults import DEFAULT_MODELS
from src.lab.nba_preview import preview_nba_game_async
from src.lab.nfl_preview import PreviewRefused, _Version, preview_week_async
from src.lab.versions import display_name
from src.models import Game, LivePrediction, LivePredictionGrade, ModelPublication, ModelVersion, NflverseGame

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/analytics/nfl", tags=["lab-public"])
nba_router = APIRouter(prefix="/analytics/nba", tags=["lab-public"])

CACHE_CONTROL = "public, max-age=60"
VARY = "Authorization, Cookie"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TrackOut(_Strict):
    n: int
    accuracy: Optional[float] = None
    accuracy_ci: list[Optional[float]]
    brier_skill: Optional[float] = None
    ci_lo: Optional[float] = None
    ci_hi: Optional[float] = None
    skill_ci_includes_zero: Optional[bool] = None
    text: str


class GradeOut(_Strict):
    home_won: int
    brier: float


class BacktestRecordOut(_Strict):
    """Numbers-only backtest evidence shown for a provisional model (re-read through a whitelist)."""
    first_season: Optional[int] = None
    last_season: Optional[int] = None
    n_predictions: Optional[int] = None
    accuracy: Optional[float] = None
    accuracy_ci: list[Optional[float]]
    brier: Optional[float] = None
    skill_vs_market: Optional[float] = None
    skill_ci: list[Optional[float]]
    n_common: int = 0
    market_compared: bool = False


class RecordOut(_Strict):
    mode: Literal["live", "provisional"]
    label: Optional[str] = None
    threshold: int
    n_graded: int
    backtest: Optional[BacktestRecordOut] = None
    disclosure: Optional[str] = None


class ModelOut(_Strict):
    model_key: str
    display_name: str
    variant: str
    version: int
    uses_weather: bool
    label: str
    track: TrackOut
    record: RecordOut
    p_home: Optional[float] = None
    pred_margin: Optional[float] = None
    market_prob: Optional[float] = None
    edge_pp: Optional[float] = None
    created_at: Optional[str] = None
    grade: Optional[GradeOut] = None


class ModelsResponse(_Strict):
    state: Literal["no_model_yet", "pending", "ok"]
    models: list[ModelOut]


def label_for(name: str, version: int, track: dict, mode: str = publishing.LIVE) -> str:
    """D-17: "{display name} v{version} - {accuracy}% winners over {n} games", or the building-record text.

    A provisional model shows the provisional label instead of a live claim."""
    if mode == publishing.PROVISIONAL:
        return f"{name} v{version} - {publishing.PROVISIONAL_LABEL}"
    if track["n"] == 0 or track["accuracy"] is None:
        return f"{name} v{version} - building live record"
    return f"{name} v{version} - {round(100.0 * track['accuracy'])}% winners over {track['n']} games"


def _backtest_whitelist(gate_json: Optional[dict]) -> Optional[dict]:
    """Numbers only, from the evidence stored at publish time; gate_json itself is never passed through."""
    bt = (gate_json or {}).get("backtest")
    if not isinstance(bt, dict):
        return None

    def num(key):
        v = bt.get(key)
        return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None

    def pair(key):
        v = bt.get(key)
        if isinstance(v, (list, tuple)) and len(v) == 2:
            return [x if isinstance(x, (int, float)) and not isinstance(x, bool) else None for x in v]
        return [None, None]

    n_common = num("n_common")
    return {
        "first_season": num("first_season"), "last_season": num("last_season"),
        "n_predictions": num("n_predictions"), "accuracy": num("accuracy"), "accuracy_ci": pair("accuracy_ci"),
        "brier": num("brier"), "skill_vs_market": num("skill_vs_market"), "skill_ci": pair("skill_ci"),
        # SRV-WR-03: evidence stored before the fix may say True for 1..4 common games; recheck the minimum here
        "n_common": int(n_common or 0),
        "market_compared": bool(bt.get("market_compared")) and int(n_common or 0) >= live.MIN_N_FOR_INTERVAL,
    }


def _uses_weather(version: ModelVersion) -> bool:
    spec = version.spec_json or {}
    keys = spec.get("feature_keys")
    if keys is None:
        keys = spec.get("features")  # a builder version's spec
    if keys is None and version.model_key in DEFAULT_MODELS:
        keys = DEFAULT_MODELS[version.model_key].feature_keys
    return any(str(k).startswith("wx_") for k in (keys or ()))


def _published_versions(db: Session, sport: str) -> list[tuple[ModelVersion, ModelPublication]]:
    """Active publications of one sport, newest version per model key (two live versions of one key never both show)."""
    rows = db.execute(
        select(ModelVersion, ModelPublication)
        .join(ModelPublication, ModelPublication.model_version_id == ModelVersion.id)
        .where(ModelPublication.retired_at.is_(None), ModelVersion.sport == sport)
        .order_by(ModelVersion.model_key, ModelVersion.version.desc(), ModelPublication.id.desc())).all()
    newest: dict[str, tuple[ModelVersion, ModelPublication]] = {}
    for version, publication in rows:
        newest.setdefault(version.model_key, (version, publication))
    return sorted(newest.values(), key=lambda vp: (vp[0].variant != "performance", vp[0].model_key))


def _track_out(track: dict) -> dict:
    return {k: track[k] for k in ("n", "accuracy", "accuracy_ci", "brier_skill", "ci_lo", "ci_hi",
                                  "skill_ci_includes_zero", "text")}


@router.get("/games/{espn_game_id}/models", response_model=ModelsResponse)
def get_game_models(response: Response, espn_game_id: str = Path(..., pattern=r"^[A-Za-z0-9_-]{1,40}$"),
                    db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = CACHE_CONTROL
    response.headers["Vary"] = VARY
    nflverse_id = db.execute(select(NflverseGame.game_id).where(NflverseGame.espn == espn_game_id)
                             .limit(1)).scalar()
    if nflverse_id is None:                                   # decision 5 = A: no nflverse match, still a 200
        return {"state": "no_model_yet", "models": []}
    return _models_response(db, "nfl", nflverse_id)


NBA_PREVIEW_HINT = ("Preview: computed now from the current inputs. The official number is recorded shortly "
                    "before tipoff.")


class NbaPreviewOut(_Strict):
    p_home: float
    source: Literal["preview"]
    hint: str


class NbaModelOut(ModelOut):
    preview: Optional[NbaPreviewOut] = None


class NbaModelsResponse(_Strict):
    state: Literal["no_model_yet", "pending", "ok"]
    models: list[NbaModelOut]


def _read_nba_models(factory, espn_game_id: str) -> dict:
    """The stored models answer plus, for each model with no official row yet, the version a preview needs.

    Runs in a worker thread with its own short Session, closed before any preview compute."""
    db = factory()
    try:
        game = db.execute(select(Game.state, Game.completed).where(
            Game.sport == "nba", Game.espn_id == espn_game_id, Game.season_type == 2).limit(1)).first()
        if game is None:
            return {"answer": {"state": "no_model_yet", "models": []}, "previewable": {}}
        answer = _models_response(db, "nba", espn_game_id)
        previewable = {}
        if game.state == "pre" and not game.completed:
            versions = {v.model_key: v for v, _p in _published_versions(db, "nba")}
            for item in answer["models"]:
                v = versions.get(item["model_key"])
                if item.get("p_home") is None and v is not None:
                    previewable[item["model_key"]] = _Version(id=int(v.id), model_key=str(v.model_key),
                                                              spec_hash=v.spec_hash, sport=str(v.sport))
        db.rollback()
        return {"answer": answer, "previewable": previewable}
    finally:
        db.close()


@nba_router.get("/games/{espn_game_id}/models", response_model=NbaModelsResponse)
async def get_nba_game_models(response: Response, espn_game_id: str = Path(..., pattern=r"^[0-9]{1,12}$"),
                              db: Session = Depends(get_db)):
    """NBA: live_predictions.game_id is the ESPN id itself; only regular-season games
    carry models. A game that has not started and has no official row also carries a labelled preview."""
    response.headers["Cache-Control"] = CACHE_CONTROL      # max-age stays below the preview TTL (300 s)
    response.headers["Vary"] = VARY
    factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
    state = await asyncio.to_thread(_read_nba_models, factory, espn_game_id)
    answer = state["answer"]
    for item in answer["models"]:
        version = state["previewable"].get(item["model_key"])
        if version is None:
            continue
        try:
            got = await preview_nba_game_async(factory, version, espn_game_id)
        except Exception:
            logger.exception("nba preview failed for game %s", espn_game_id)
            got = None
        if got is not None:
            item["preview"] = {"p_home": float(got["p_home"]), "source": "preview", "hint": NBA_PREVIEW_HINT}
    return answer


def _models_response(db: Session, sport: str, game_key: str) -> dict:
    """Shared builder: published models of one sport with the live prediction stored under `game_key`."""
    published = _published_versions(db, sport)
    if not published:
        return {"state": "no_model_yet", "models": []}

    out, any_prediction = [], False
    for version, publication in published:
        track = live.track_record(db, version.id)
        if (publication.mode == publishing.PROVISIONAL and not publishing.below_market_accepted(publication)
                and publishing.interval_failed(track)):
            continue                      # hidden at once; the grader job retires it on its next tick
        mode = publishing.record_mode(publication, track)
        name = display_name(version.model_key, version.spec_json)
        provisional = mode == publishing.PROVISIONAL
        item = {
            "model_key": version.model_key, "display_name": name, "variant": version.variant,
            "version": int(version.version), "uses_weather": _uses_weather(version),
            "label": label_for(name, int(version.version), track, mode), "track": _track_out(track),
            "record": {
                "mode": mode, "label": publishing.PROVISIONAL_LABEL if provisional else None,
                "threshold": int(settings.lab_publish_min_predictions), "n_graded": int(track["n"]),
                "backtest": _backtest_whitelist(publication.gate_json) if provisional else None,
                "disclosure": (publishing.BELOW_MARKET_DISCLOSURE
                               if publishing.below_market_accepted(publication) else None),
            },
        }
        row = db.execute(select(LivePrediction).where(
            LivePrediction.model_version_id == version.id, LivePrediction.game_id == game_key)).scalars().first()
        if row is not None:
            any_prediction = True
            grade = db.execute(select(LivePredictionGrade).where(
                LivePredictionGrade.prediction_id == row.id)).scalars().first()
            item.update({
                "p_home": row.p_home, "pred_margin": row.pred_margin, "market_prob": row.market_prob,
                "edge_pp": None if row.market_prob is None else round(100.0 * (row.p_home - row.market_prob), 2),
                "created_at": None if row.created_at is None else row.created_at.isoformat(),
                "grade": None if grade is None else {"home_won": int(grade.home_won), "brier": float(grade.brier)},
            })
        out.append(item)
    if not out:                                               # every published model was hidden by the interval rule
        return {"state": "no_model_yet", "models": []}
    return {"state": "ok" if any_prediction else "pending", "models": out}


# ---------------------------------------------------------------------------------------------------------------
# GET /analytics/nfl/slate: one week of the published model's numbers (plan 17-07)
# ---------------------------------------------------------------------------------------------------------------

SLATE_SEASON_MIN, SLATE_SEASON_MAX = 2016, 2100
SLATE_WEEK_MIN, SLATE_WEEK_MAX = 1, 25


class SlateModelOut(_Strict):
    display_name: str
    version: int
    label: str
    provisional: bool


class SlateLiveTile(_Strict):
    won: int
    lost: int
    n: int
    accuracy_pct: Optional[float] = None
    provisional: bool
    empty: bool


class SlateBacktestTile(_Strict):
    accuracy_pct: Optional[float] = None
    n: int
    skill: Optional[float] = None
    window: str
    provisional_label: Optional[str] = None


class SlateRecordOut(_Strict):
    live: SlateLiveTile
    backtest: SlateBacktestTile
    disclosure: Optional[str] = None


class SlateRowOut(_Strict):
    game_id: str
    espn_id: Optional[str] = None
    away_abbr: Optional[str] = None
    away_name: Optional[str] = None
    home_abbr: Optional[str] = None
    home_name: Optional[str] = None
    kickoff_utc: Optional[str] = None
    status: Literal["scheduled", "final"]
    home_score: Optional[int] = None
    away_score: Optional[int] = None
    pick_abbr: Optional[str] = None
    win_pct: Optional[float] = None
    market_pct: Optional[float] = None
    edge_pts: Optional[float] = None
    edge_highlight: bool = False
    why: Optional[str] = None
    source: Optional[Literal["preview", "official", "replayed"]] = None
    result: Optional[Literal["correct", "missed", "none", "no_pick"]] = None
    result_text: Optional[str] = None


class SlateResponse(_Strict):
    season: int
    week: int
    model: Optional[SlateModelOut] = None
    reason: Optional[Literal["no_published_model"]] = None
    record: Optional[SlateRecordOut] = None
    rows: list[SlateRowOut]
    preview_hint: str
    provisional_help: str


def _empty_slate(season: int, week: int) -> dict:
    return {"season": season, "week": week, "model": None, "reason": "no_published_model", "record": None,
            "rows": [], "preview_hint": nfl_slate.PREVIEW_HINT, "provisional_help": nfl_slate.PROVISIONAL_HELP}


def _read_slate(factory, season: int, week: int) -> Optional[dict]:
    """All database reads for the slate in one short Session (closed before any preview compute)."""
    db = factory()
    try:
        chosen = None
        for version, publication in _published_versions(db, "nfl"):
            track = live.track_record(db, version.id)
            if (publication.mode == publishing.PROVISIONAL and not publishing.below_market_accepted(publication)
                    and publishing.interval_failed(track)):
                continue                  # same hide rule as the game models route; accepted publications stay
            chosen = (version, publication, track)
            break
        if chosen is None:
            return None
        version, publication, track = chosen
        mode = publishing.record_mode(publication, track)
        name = display_name(version.model_key, version.spec_json)
        inputs = nfl_slate.load_slate_inputs(db, version, season, week)
        return {
            "version": _Version(id=int(version.id), model_key=str(version.model_key), spec_hash=version.spec_hash,
                                sport=str(version.sport)),
            "model": {"display_name": name, "version": int(version.version),
                      "label": label_for(name, int(version.version), track, mode),
                      "provisional": mode == publishing.PROVISIONAL},
            "disclosure": publishing.BELOW_MARKET_DISCLOSURE if publishing.below_market_accepted(publication) else None,
            "inputs": inputs,
        }
    finally:
        db.close()


@router.get("/slate", response_model=SlateResponse)
async def get_slate(response: Response,
                    season: int = Query(..., ge=SLATE_SEASON_MIN, le=SLATE_SEASON_MAX),
                    week: int = Query(..., ge=SLATE_WEEK_MIN, le=SLATE_WEEK_MAX),
                    db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = CACHE_CONTROL      # max-age stays below the preview TTL (300 s)
    response.headers["Vary"] = VARY
    factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)   # the request Session is never used to read
    state = await asyncio.to_thread(_read_slate, factory, season, week)
    if state is None:
        return _empty_slate(season, week)
    inputs = state["inputs"]
    preview_map: dict = {}
    if nfl_slate.needs_preview(inputs):
        try:
            preview_map = await preview_week_async(factory, state["version"], season, week)
        except PreviewRefused:
            logger.warning("slate preview refused for %s week %s", season, week)
        except Exception:
            logger.exception("slate preview failed for %s week %s", season, week)   # rows then show no preview
    built = nfl_slate.build_slate(inputs, preview_map, disclosure=state["disclosure"])
    return {"season": season, "week": week, "model": state["model"], "reason": None, **built}
