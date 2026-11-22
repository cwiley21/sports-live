"""Phase 11 preflight: symbol-presence gate.

Reads source files as text and uses ast.parse. Never imports main or any src
module (main.py runs init_db at import time).
"""

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

STOP_MSG = "Phase 10 is not merged: STOP and report; do not stub Phase 10 symbols"
STOP_MSG_FULL = (
    "Phase 10 is not fully merged: STOP and report; do not stub Phase 10 symbols"
)


def _tree(rel: str) -> ast.Module:
    path = ROOT / rel
    assert path.exists(), f"{rel}: file is missing"
    return ast.parse(path.read_text(encoding="utf-8"), filename=rel)


def _top_level_names(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    pending = list(tree.body)
    while pending:
        node = pending.pop()
        # Engine initialization is guarded by a module-level try/except. These
        # are still public bindings; never descend into function/class locals.
        if isinstance(node, ast.Try):
            pending.extend(node.body + node.orelse + node.finalbody)
            for handler in node.handlers:
                pending.extend(handler.body)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    names.add(t.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
    return names


def _class_members(tree: ast.Module, cls: str) -> set[str]:
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == cls:
            out: set[str] = set()
            for item in node.body:
                if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                    out.add(item.target.id)
                elif isinstance(item, ast.Assign):
                    for t in item.targets:
                        if isinstance(t, ast.Name):
                            out.add(t.id)
                elif isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    out.add(item.name)
            return out
    return set()


SYMBOLS: dict[str, list[str]] = {
    "main.py": [
        "lifespan", "csrf_origin_check", "_is_blocked_cookie_write",
        "_require_development", "_require_signed_in", "_resolve_predictions",
        "_run_sgp_resolution", "_run_parlay_resolution", "_register_sgp_job",
        "_register_parlay_job", "_purge_expired_advice_cache",
        "CurrentUserResponse", "_current_user_response", "get_current_user",
        "update_current_user", "trigger_resolve_predictions",
        "http_exception_handler", "SGP_JOB_OPTIONS", "PARLAY_JOB_OPTIONS",
        "SPORT_DATA",
    ],
    # PostgreSQL initialization validates an explicitly migrated schema. The
    # retired SQLite repair helpers are no longer part of this interface.
    "src/core/database.py": ["init_db", "get_db", "engine", "SessionLocal"],
    "src/core/db_engine.py": ["create_db_engine"],
    "src/core/migrations.py": ["upgrade_to_head", "assert_schema_at_head", "head_revision"],
    "src/core/auth.py": ["handle_oauth_callback", "_apply_verified_email"],
    "src/core/identity.py": [
        "resolve_request_user", "get_optional_user", "get_or_create_dev_user",
    ],
    "src/core/upstream.py": ["upstream_client", "http_pool", "coalesce", "memoize"],
    "src/core/resilience.py": [
        "redact_secrets", "redact_url", "raise_for_status_redacted",
        "retry_with_backoff", "CircuitBreaker", "RetryPolicy", "FreshOrStaleCache",
        "espn_circuit_breaker", "odds_circuit_breaker",
    ],
    "src/core/parlay_resolution.py": ["resolve_parlay_predictions"],
    "src/core/sgp_resolution.py": ["resolve_sgp_predictions", "_find_row"],
    "src/core/resolution.py": ["determine_outcome", "is_ready_to_resolve", "is_void"],
    "src/ingest/live.py": ["register_ingest_jobs", "_safe"],
    "src/ingest/sports/__init__.py": ["get_parser"],
    # ingest_circuit_breaker lives here, not in src/core/resilience.py
    "src/ingest/espn_client.py": ["EspnIngestClient", "ingest_circuit_breaker"],
    "src/data/odds.py": ["fetch_game_odds", "fetch_espn_game_odds"],
    "src/data/scoreboards.py": ["fetch_scoreboard", "raw_scoreboards"],
    "src/data/nfl.py": [
        "get_game_summary", "get_team_roster", "get_news", "get_player_gamelog",
    ],
    "src/data/player_queries.py": ["match_players_by_names", "match_player_by_name"],
    "src/config/settings.py": ["Settings"],
    "src/models.py": [
        "User", "UserIdentity", "AuthSession", "Prediction", "ParlayLeg",
        "GameOdds", "PlayerProp", "Player", "PlayerStatus", "Game",
        "PlayerGameStat", "TeamGameStat", "LLMAdviceCache",
    ],
}


@pytest.mark.parametrize("rel", sorted(SYMBOLS))
def test_symbols_present(rel):
    names = _top_level_names(_tree(rel))
    missing = [s for s in SYMBOLS[rel] if s not in names]
    assert not missing, f"{rel}: missing symbol(s) {missing}"


def test_settings_fields():
    members = _class_members(_tree("src/config/settings.py"), "Settings")
    required = [
        "ingest_jobs_enabled", "odds_api_key", "auth_dev_bypass", "cors_origins",
        "dev_bypass_enabled",
    ]
    missing = [s for s in required if s not in members]
    assert not missing, f"src/config/settings.py: Settings missing {missing}"


def test_phase10_is_merged():
    lq = ROOT / "src/data/live_quotes.py"
    assert lq.exists(), f"src/data/live_quotes.py: missing. {STOP_MSG}"
    names = _top_level_names(_tree("src/data/live_quotes.py"))
    required = [
        "_quota_allows_fetch", "_fetch_odds_api_sport", "get_live_quotes",
        "get_live_quote", "assert_market_live", "LiveQuoteResult",
        "LiveQuoteError", "live_odds_breaker", "_paid_fetch_lock",
    ]
    missing = [s for s in required if s not in names]
    assert not missing, f"src/data/live_quotes.py: missing {missing}. {STOP_MSG}"
    assert (ROOT / "src/core/live_odds.py").exists(), (
        f"src/core/live_odds.py: missing. {STOP_MSG}"
    )
    main_names = _top_level_names(_tree("main.py"))
    for s in ("_price_pregame_straight", "_parlay_fetch_game"):
        assert s in main_names, f"main.py: missing {s}. {STOP_MSG}"
    assert "shown_odds" in _class_members(_tree("main.py"), "PredictionCreate"), (
        f"main.py: PredictionCreate lacks shown_odds. {STOP_MSG}"
    )


def _phase10_missing(root: Path) -> list[str]:
    """Missing Phase 10 deliverables; the .planning summaries are only checked
    when the .planning directory exists (it is absent in the public export)."""
    missing = []
    for rel in ("tests/test_live_parlay.py", "frontend/src/utils/liveOdds.ts"):
        if not (root / rel).exists():
            missing.append(rel)
    planning = root / ".planning"
    if planning.exists():
        phase10 = planning / "phases/10-live-betting-game-parlays"
        for n in range(5, 10):
            rel = f"10-{n:02d}-SUMMARY.md"
            if not (phase10 / rel).exists():
                missing.append(f".planning/phases/10-live-betting-game-parlays/{rel}")
    return missing


def test_phase10_plans_05_to_10_landed():
    missing = _phase10_missing(ROOT)
    assert not missing, f"missing {missing}. {STOP_MSG_FULL}"


def test_phase10_landed_check_without_planning_dir(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_live_parlay.py").write_text("")
    (tmp_path / "frontend/src/utils").mkdir(parents=True)
    (tmp_path / "frontend/src/utils/liveOdds.ts").write_text("")
    assert not (tmp_path / ".planning").exists()
    assert _phase10_missing(tmp_path) == []
    (tmp_path / "frontend/src/utils/liveOdds.ts").unlink()
    assert _phase10_missing(tmp_path) == ["frontend/src/utils/liveOdds.ts"]


def test_phase10_settings_gate():
    members = _class_members(_tree("src/config/settings.py"), "Settings")
    assert "live_odds_api_credit_cap_per_month" in members, (
        "src/config/settings.py: Settings lacks live_odds_api_credit_cap_per_month. "
        + STOP_MSG
    )
