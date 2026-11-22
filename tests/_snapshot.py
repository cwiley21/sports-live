"""Characterization snapshot helper.

Snapshots live in tests/fixtures/characterization/{name}.json. A missing snapshot FAILS
(never auto-creates). Writing is only allowed with UPDATE_SNAPSHOTS=1.

Do not regenerate to make a refactor pass. Regeneration is a reviewed act.
"""
import difflib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

SNAPSHOT_DIR = Path(__file__).parent / "fixtures" / "characterization"
VOLATILE_KEYS = {"lastUpdated", "last_updated", "created_at", "updated_at", "timestamp",
                 "fetched_at", "generated_at"}
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")
_MARK = "<volatile>"


def _recent_iso(value: str) -> bool:
    if not _ISO.match(value):
        return False
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return abs(datetime.now(timezone.utc) - parsed) <= timedelta(minutes=10)


def normalize(obj):
    if isinstance(obj, dict):
        out = {}
        for key, value in obj.items():
            if key in VOLATILE_KEYS or (key == "id" and "created_at" in obj):
                out[key] = _MARK
            else:
                out[key] = normalize(value)
        return out
    if isinstance(obj, list):
        return [normalize(item) for item in obj]
    if isinstance(obj, str) and _recent_iso(obj):
        return _MARK
    return obj


def _dump(payload) -> str:
    return json.dumps(normalize(payload), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def snapshot_path(name: str) -> Path:
    return SNAPSHOT_DIR / f"{name}.json"


def assert_matches_snapshot(name: str, payload) -> None:
    path = snapshot_path(name)
    text = _dump(payload)
    if os.environ.get("UPDATE_SNAPSHOTS") == "1":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        return
    assert path.exists(), f"missing snapshot {path.name}; regenerate only via reviewed UPDATE_SNAPSHOTS=1"
    expected = path.read_text(encoding="utf-8")
    if expected != text:
        diff = "".join(difflib.unified_diff(expected.splitlines(True), text.splitlines(True),
                                            "snapshot", "actual"))
        raise AssertionError(f"snapshot {name} differs:\n{diff}")
