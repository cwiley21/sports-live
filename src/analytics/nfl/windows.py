"""Window labels, percentile and standardisation maths (UD-2, UD-3, A-8). No DB access."""

from __future__ import annotations

import math

SEASON_TYPES = ("REG", "POST", "BOTH")
WINDOWS = ("season", "l5", "l10")
EDGE_SD = 0.25  # A-8 tunable: minimum standardised gap that counts as an edge
Z_CLAMP = 2.5


def normalise_season_type(value: str) -> str:
    """Return REG, POST or BOTH (case-insensitive). BOTH means no season_type filter (D-11)."""
    v = str(value).strip().upper() if value is not None else ""
    if v not in SEASON_TYPES:
        raise ValueError(f"season_type must be one of {SEASON_TYPES}")
    return v


def normalise_window(value: str) -> str:
    v = str(value).strip().lower() if value is not None else ""
    if v not in WINDOWS:
        raise ValueError(f"window must be one of {WINDOWS}")
    return v


def window_games(window: str, c: int) -> int:
    """Real game count covered by a window given c completed games."""
    window = normalise_window(window)
    c = max(0, int(c))
    if window == "l5":
        return min(5, c)
    if window == "l10":
        return min(10, c)
    return c


def _count_text(k: int) -> str:
    return "Last game" if k == 1 else f"Last {k} games"


def window_labels(c: int, *, requested: str | None = None) -> list[dict]:
    """Toggle buttons per the UD-2 table: [{id, text, accessible, selected}]. Empty at c=0."""
    c = max(0, int(c))
    if c == 0:
        return []
    out = []
    # L5
    if c >= 5:
        out.append({"id": "l5", "text": "L5", "accessible": "Last 5 games"})
    else:
        label = _count_text(c)
        out.append({"id": "l5", "text": label, "accessible": label})
    # L10: hidden when it matches the L5 set (c <= 5)
    if c >= 10:
        out.append({"id": "l10", "text": "L10", "accessible": "Last 10 games"})
    elif c > 5:
        label = _count_text(c)
        out.append({"id": "l10", "text": label, "accessible": label})
    out.append({"id": "season", "text": "Season", "accessible": "Season"})
    for item in out:
        item["selected"] = item["id"] == requested
    return out


def mid_rank_percentile(value: float, values, higher_better: bool = True) -> int:
    """Mid-rank percentile 0..100: 100*(below + 0.5*equal)/N; inverted when lower is better."""
    vals = list(values)
    n = len(vals)
    if n == 0:
        raise ValueError("empty cohort")
    equal = sum(1 for v in vals if v == value)
    beyond = sum(1 for v in vals if (v < value if higher_better else v > value))
    return int(math.floor(100.0 * (beyond + 0.5 * equal) / n + 0.5))


def below_floor(n, floor) -> bool:
    return n is None or n < floor


def percentile_for(value, values, *, higher_better: bool = True, n=None, floor=0) -> dict:
    """Percentile for a subject; None when the subject is below the sample floor (D-08)."""
    vals = list(values)
    out = {"percentile": None, "cohort_size": len(vals), "has_peers": len(vals) > 1}
    if value is None or not vals or (n is not None and below_floor(n, floor)):
        return out
    out["percentile"] = mid_rank_percentile(value, vals, higher_better)
    return out


def standardise(value, mean, sd, clamp: float = Z_CLAMP) -> float:
    """Clamped z-score; zero or missing SD gives 0."""
    if value is None or mean is None or not sd:
        return 0.0
    z = (value - mean) / sd
    return max(-clamp, min(clamp, z))


def edge_verdict(off_z: float, def_z: float) -> dict:
    """Offense-vs-defense comparison. Both z-scores are oriented so higher is better for that unit."""
    gap = round(off_z - def_z, 9)
    if abs(gap) < EDGE_SD:
        return {"verdict": "even", "side": None, "gap": gap}
    return {"verdict": "edge", "side": "offense" if gap > 0 else "defense", "gap": gap}
