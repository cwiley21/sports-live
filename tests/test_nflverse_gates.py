"""Phase 12 static gates (plan 12-23): FTN isolation, no pressure metric, credit text, pins shipped."""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FTN_RE = re.compile(r"NflverseFtnPlay|nflverse_ftn_plays|n_blitzers")
FTN_ALLOWED = {
    "src/models.py",
    "src/nflverse/load.py",
    "src/nflverse/rollup.py",
    "src/nflverse/parse.py",
    "src/nflverse/columns.py",
    "src/nflverse/jobs.py",
}


def _code_lines(path: Path):
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.lstrip().startswith("#"):
            continue
        yield line


def test_ftn_rows_confined_to_import_layer():
    offenders = []
    for path in (ROOT / "src").rglob("*.py"):
        rel = path.relative_to(ROOT).as_posix()
        if rel in FTN_ALLOWED:
            continue
        if any(FTN_RE.search(line) for line in _code_lines(path)):
            offenders.append(rel)
    assert offenders == []
    for sub in ("src/api", "src/analytics", "src/providers"):
        for path in (ROOT / sub).rglob("*.py"):
            assert not any(FTN_RE.search(line) for line in _code_lines(path)), path


def test_no_pressure_metric():
    from src.analytics import registry
    from src.analytics.nfl.catalog import CATALOG

    registry.ensure_loaded()
    keys = list(CATALOG) + [m.key for m in registry.all_metrics()]
    assert [k for k in keys if "pressure" in k.lower()] == []


def test_ftn_credit_and_notice():
    tsx = (ROOT / "frontend/src/components/analytics/AxAttribution.tsx").read_text(encoding="utf-8")
    assert "FTN Data via nflverse" in tsx
    notice = (ROOT / "tests/fixtures/nflverse/NOTICE.md").read_text(encoding="utf-8")
    assert "CC BY-SA 4.0" in notice


def test_pinned_stats_shipped():
    from src.models import UserPinnedMetric  # noqa: F401

    src = (ROOT / "src/api/nfl_pins.py").read_text(encoding="utf-8")
    assert re.search(r'@router\.get\(\s*"/pins"', src)
    assert re.search(r'@router\.put\(\s*"/pins"', src)


def test_no_dependency_changes_since_phase_start():
    # Phase 12 start: first commit that touched src/nflverse is not fixed; compare to Phase 11 baseline.
    from tests._dependency_gate import unapproved_new_dependencies

    assert unapproved_new_dependencies("05ba388") == set()
