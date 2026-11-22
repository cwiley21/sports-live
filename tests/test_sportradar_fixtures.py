"""Fixture hygiene: synthetic only, no real Sportradar payloads or keys committed."""
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests/fixtures/sportradar"


def test_notice_states_provenance():
    notice = (FIX / "NOTICE.md").read_text(encoding="utf-8")
    assert "hand-written" in notice
    assert "no Sportradar data" in notice


def test_all_json_fixtures_load():
    files = list(FIX.glob("*.json"))
    assert files
    for f in files:
        json.loads(f.read_text(encoding="utf-8"))


def test_live_dir_untracked():
    out = subprocess.run(
        ["git", "ls-files", "tests/fixtures/sportradar/_live"],
        cwd=ROOT, capture_output=True, text=True, check=True,
    )
    assert out.stdout.strip() == ""


def test_no_key_like_runs():
    for f in FIX.iterdir():
        if f.is_file():
            text = f.read_text(encoding="utf-8")
            assert not re.search(r"(?<![A-Za-z0-9-])[A-Za-z0-9]{40}(?![A-Za-z0-9-])", text), f.name
