"""Coverage guard for the backend CI batches."""

from __future__ import annotations

import importlib.util
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_SPEC = importlib.util.spec_from_file_location(
    "check_ci_batches", _ROOT / "scripts" / "check_ci_batches.py"
)
assert _SPEC and _SPEC.loader
guard = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(guard)


def _touch(base: Path, *names: str) -> None:
    for name in names:
        p = base / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("")


def test_covered_tree_has_no_uncovered(tmp_path):
    _touch(tmp_path, "test_alpha.py", "test_mid.py", "test_zeta.py", "lab/test_x.py")
    assert guard.find_uncovered(tmp_path) == []


def test_digit_or_underscore_names_are_uncovered(tmp_path):
    _touch(tmp_path, "test_1abc.py", "test__x.py", "test_alpha.py")
    assert guard.find_uncovered(tmp_path) == ["test_1abc.py", "test__x.py"]


def test_unexpected_subdirectory_is_uncovered(tmp_path):
    _touch(tmp_path, "test_alpha.py", "other/test_y.py")
    assert guard.find_uncovered(tmp_path) == ["other/test_y.py"]


def test_real_tree_is_fully_covered():
    assert guard.find_uncovered(_ROOT / "tests") == []
