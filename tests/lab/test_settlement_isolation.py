"""Published model output never touches settlement or user picks (D-19, T-15-48).

Static checks only: no settlement module imports src.lab, no lab module imports settlement, and the live and
publish code never reference a user-pick model or table. The end-to-end proof (the writer and grader leave the
pick tables exactly as they were) is `test_writer_then_grader_...` in test_live_writer.py.
"""
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import func, select, text

from src.lab import live
from src.models import Game, Prediction, SGPPick, User, user_predictions
from tests.lab._live_helpers import E1, G1, MIN_TRAIN, history_odds, live_rows, make_version, minutes_before, \
    prepare_league

ROOT = Path(__file__).resolve().parents[2]
SETTLEMENT_FILES = ([ROOT / "src" / "core" / "resolution.py", ROOT / "src" / "core" / "sgp_resolution.py",
                     ROOT / "src" / "core" / "parlay_resolution.py"]
                    + sorted((ROOT / "src" / "settlement").rglob("*.py")))
LAB_FILES = sorted((ROOT / "src" / "lab").rglob("*.py")) + [ROOT / "src" / "api" / "lab.py",
                                                            ROOT / "src" / "api" / "lab_public.py"]

IMPORTS_LAB = re.compile(r"^\s*(from|import)\s+src\.lab\b|^\s*from\s+src\s+import\s+.*\blab\b", re.M)
IMPORTS_SETTLEMENT = re.compile(
    r"^\s*(from|import)\s+src\.(settlement|core\.resolution|core\.sgp_resolution|core\.parlay_resolution)\b"
    r"|^\s*from\s+src\.core\s+import\s+.*\b(resolution|sgp_resolution|parlay_resolution)\b"
    r"|^\s*from\s+src\s+import\s+.*\bsettlement\b", re.M)
PICK_REFERENCES = re.compile(
    r"\b(Prediction|SGPPick|ParlayLeg)\b"                               # model classes (case-sensitive)
    r"|\b(user_predictions|sgp_picks|parlay_legs)\b"                     # association and pick tables
    r"|(?i:\b(FROM|JOIN|INTO|UPDATE)\s+predictions\b)", re.M)           # the predictions table in SQL


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_the_settlement_modules_exist_so_the_scan_is_not_vacuous():
    names = {p.name for p in SETTLEMENT_FILES}
    assert {"resolution.py", "sgp_resolution.py", "parlay_resolution.py", "policy.py", "__init__.py"} <= names


@pytest.mark.parametrize("path", SETTLEMENT_FILES, ids=lambda p: p.name)
def test_settlement_modules_never_import_src_lab(path):
    assert not IMPORTS_LAB.search(_read(path)), f"{path} imports src.lab"


@pytest.mark.parametrize("path", LAB_FILES, ids=lambda p: str(p.relative_to(ROOT)))
def test_lab_modules_never_import_settlement(path):
    assert not IMPORTS_SETTLEMENT.search(_read(path)), f"{path} imports a settlement module"


@pytest.mark.parametrize("name", ["live.py", "publish.py", "versions.py", "predict.py"])
def test_live_and_publish_code_never_reference_pick_tables(name):
    source = _read(ROOT / "src" / "lab" / name)
    assert not PICK_REFERENCES.search(source), f"src/lab/{name} references a user-pick model or table"


def test_the_scans_can_fail():
    """The patterns catch what they are meant to catch."""
    assert IMPORTS_LAB.search("def f():\n    from src.lab import live\n")
    assert IMPORTS_SETTLEMENT.search("from src.settlement import policy\n")
    assert IMPORTS_SETTLEMENT.search("    from src.core.parlay_resolution import x\n")
    assert PICK_REFERENCES.search("from src.models import Prediction\n")
    assert PICK_REFERENCES.search("SELECT * FROM user_predictions")
    assert not PICK_REFERENCES.search("INSERT INTO live_predictions (x) FROM backtest_predictions")
