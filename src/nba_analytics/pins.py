"""Per-user pinned NBA metrics (the NBA twin of src/api/nfl_pins.py), as a plain service.

No HTTP here: the router (plan 13) turns a PinError into a 422 (401 for "unauthenticated") and
resolves the user with resolve_request_user. Rows live in user_pinned_metrics with sport "nba";
the scope column (String(8)) holds "player" or "team", so no schema change is needed.

Learner note: a pin is only a saved preference (which metric rows lead a page). Validation uses an
explicit allowlist per scope because the registry also holds metrics the tables do not show as
rows (on/off, lineups, zones); pinning one of those would save a key the page can never render.
"""
from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from src.analytics import registry
from src.models import UserPinnedMetric

SPORT = "nba"
MAX_PINS = 8  # per sport and scope, same limit as the NFL pins
SCOPES = ("player", "team")

PINNABLE_PLAYER = frozenset({"ts_pct", "efg_pct", "usage_pct", "ast_rate", "tov_rate"})  # onoff_diff is NOT pinnable
PINNABLE_TEAM = frozenset({
    "team_net_rating", "pace", "team_off_rating", "team_def_rating", "team_efg_pct", "team_tov_rate",
    "team_opp_efg_pct", "team_opp_tov_rate",
})
_PINNABLE = {"player": PINNABLE_PLAYER, "team": PINNABLE_TEAM}


class PinError(Exception):
    """A rejected pin request. `code` is the machine-readable reason the router returns as the 422 detail.

    Codes match the NFL router: duplicate_metric_key, unknown_metric_key, metric_scope_mismatch,
    too_many_pins; plus invalid_scope and unauthenticated (the router maps that one to 401).
    """

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _check_scope(scope: str) -> str:
    if scope not in SCOPES:
        raise PinError("invalid_scope")
    return scope


def _nba_metric_keys() -> frozenset[str]:
    """Registry keys that belong to the NBA (sports includes nba): the source of truth for 'known'."""
    return frozenset(m.key for m in registry.all_metrics() if "nba" in m.sports)


def pinned_keys_for(db: Session, user, scope: str) -> list[str]:
    """Ordered NBA pinned keys for the user and scope; guests (None) get []. NFL pins are never returned."""
    _check_scope(scope)
    if user is None:
        return []
    rows = db.execute(
        select(UserPinnedMetric.metric_key)
        .where(UserPinnedMetric.user_id == user.id, UserPinnedMetric.sport == SPORT,
               UserPinnedMetric.scope == scope)
        .order_by(UserPinnedMetric.position, UserPinnedMetric.id)).all()
    return [r[0] for r in rows]


def validate_pins(keys, scope: str) -> list[str]:
    """Return the keys as a list, or raise PinError. Nothing is written."""
    _check_scope(scope)
    if not isinstance(keys, (list, tuple)):
        raise PinError("unknown_metric_key")
    keys = list(keys)
    if len(keys) > MAX_PINS:
        raise PinError("too_many_pins")
    if len(set(map(str, keys))) != len(keys):
        raise PinError("duplicate_metric_key")
    known = _nba_metric_keys()
    other = _PINNABLE["team" if scope == "player" else "player"]
    for key in keys:
        if not isinstance(key, str) or key not in known:
            raise PinError("unknown_metric_key")
        if key in _PINNABLE[scope]:
            continue
        # A real NBA key that belongs to the other scope is a scope mix-up; any other key
        # (on/off, lineup and zone metrics, Sportradar-only metrics) is simply not pinnable.
        raise PinError("metric_scope_mismatch" if key in other else "unknown_metric_key")
    return keys


def replace_pins(db: Session, user, scope: str, keys) -> list[str]:
    """Replace the user's whole NBA pin list for the scope in one transaction (T-14-47, T-14-48).

    Positions follow the input order. NFL rows (and the other NBA scope) are untouched. A guest
    (None user) is refused here as well as at the router.
    """
    if user is None:
        raise PinError("unauthenticated")
    keys = validate_pins(keys, scope)
    try:
        db.execute(delete(UserPinnedMetric).where(
            UserPinnedMetric.user_id == user.id, UserPinnedMetric.sport == SPORT,
            UserPinnedMetric.scope == scope))
        for position, key in enumerate(keys):
            db.add(UserPinnedMetric(user_id=user.id, sport=SPORT, scope=scope, metric_key=key,
                                    position=position))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return pinned_keys_for(db, user, scope)
