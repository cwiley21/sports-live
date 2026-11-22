"""Pure stat-string helpers and name normalization for ESPN payloads. Stdlib only, no I/O.

All parsers return None on None / "" / "--" / unparseable input instead of raising.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime
from typing import Optional

_EMPTY = {"", "--", "-", "—"}


def _clean(s) -> Optional[str]:
    if s is None:
        return None
    s = str(s).strip()
    return None if s in _EMPTY else s


def to_int(s) -> Optional[int]:
    s = _clean(s)
    if s is None:
        return None
    try:
        return int(float(s.replace(",", "").lstrip("+")))
    except ValueError:
        return None


def to_float(s) -> Optional[float]:
    s = _clean(s)
    if s is None:
        return None
    try:
        return float(s.replace(",", "").lstrip("+"))
    except ValueError:
        return None


def _split_pair(s, sep_class: str) -> Optional[tuple[int, int]]:
    s = _clean(s)
    if s is None:
        return None
    m = re.fullmatch(r"\s*(\d+)\s*" + sep_class + r"\s*(\d+)\s*", s)
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


def split_made_att(s) -> Optional[tuple[int, int]]:
    """'18/20' or '36-76' -> (18, 20)."""
    return _split_pair(s, r"[/\-]")


def split_sacks(s) -> Optional[tuple[int, int]]:
    """'3-18' -> (sacks, yards)."""
    return _split_pair(s, r"\-")


def parse_minutes(s) -> Optional[float]:
    """'34' -> 34.0 ; '34:12' -> 34.2 (minutes)."""
    s = _clean(s)
    if s is None:
        return None
    if ":" in s:
        m, _, sec = s.partition(":")
        try:
            return int(m) + int(sec) / 60.0
        except ValueError:
            return None
    return to_float(s)


def parse_signed_int(s) -> Optional[int]:
    s = _clean(s)
    if s is None:
        return None
    try:
        return int(s)
    except ValueError:
        return None


def parse_clock_seconds(s) -> Optional[int]:
    """'34:54' -> 2094."""
    s = _clean(s)
    if s is None:
        return None
    m = re.fullmatch(r"(\d+):(\d{1,2})", s)
    if not m:
        return None
    return int(m.group(1)) * 60 + int(m.group(2))


def map_roster_status(
    status_type,
    status_name,
    injury_statuses: Optional[list] = None,
    group: Optional[str] = None,
) -> str:
    """Map ESPN status text to one of active|ir|suspended|inactive|free_agent.

    Injury designations (Out/Questionable/Day-To-Day) alone do not change roster status.
    """
    g = (group or "").lower().replace(" ", "")
    texts = [str(x).lower() for x in (status_type, status_name, *(injury_statuses or [])) if x]
    blob = " | ".join(texts)
    if g == "injuredreserveorout" or "injured reserve" in blob or "out for season" in blob:
        return "ir"
    if g == "suspended" or "suspen" in blob:
        return "suspended"
    if "inactive" in blob or "not active" in blob:
        return "inactive"
    if "free agent" in blob or "released" in blob or "waived" in blob:
        return "free_agent"
    return "active"


_SUFFIXES = {"jr", "sr", "ii", "iii", "iv"}


def fold_name(name) -> str:
    """Canonical name for matching: 'Luka Doncic' accents stripped; 'Michael Porter Jr.' -> 'michael porter'."""
    if not name:
        return ""
    s = unicodedata.normalize("NFKD", str(name))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = s.replace(".", "").replace("'", "").replace("’", "").replace("-", " ")
    parts = s.split()
    while len(parts) > 1 and parts[-1] in _SUFFIXES:
        parts.pop()
    return " ".join(parts)


def outs_from_ip(value) -> Optional[int]:
    """Baseball innings notation to integer outs: 6.2 -> 20, 0.1 -> 1, 7 -> 21.

    The digit after the point is outs (0-2), not a decimal fraction.
    """
    s = _clean(value)
    if s is None:
        return None
    whole, _, frac = s.partition(".")
    try:
        w = int(whole) if whole else 0
        f = int(frac[:1]) if frac else 0
    except ValueError:
        return None
    if f not in (0, 1, 2) or w < 0:
        return None
    return w * 3 + f


def parse_birth_date(value) -> Optional[date]:
    """ISO ``dateOfBirth`` ("1999-02-28T08:00Z") or ESPN ``displayDOB`` -> date; None if unusable.

    The display form is numeric ``d/m/yyyy`` or ``m/d/yyyy`` (ESPN has sent ``28/2/1999``). When
    both parts are 12 or less and differ the order cannot be known, so the result is None rather
    than a possibly wrong date; the roster route supplies those from the ISO field. Never raises.
    """
    try:
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        s = _clean(value)
        if s is None:
            return None
        if len(s) >= 10 and s[4:5] == "-":
            return date.fromisoformat(s[:10])
        m = re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", s)
        if m:
            a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if a > 12 and b <= 12:
                return date(y, b, a)
            if b > 12 and a <= 12:
                return date(y, a, b)
            if a == b and a <= 12:
                return date(y, a, b)
            return None
        for fmt in ("%b %d, %Y", "%B %d, %Y"):
            try:
                return datetime.strptime(s, fmt).date()
            except ValueError:
                pass
    except (ValueError, TypeError, OverflowError):
        pass
    return None
