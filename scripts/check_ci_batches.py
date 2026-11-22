"""Fail if any test file is not covered by one of the four backend CI batches.

The batch rules mirror .github/workflows/backend.yml. Standard library only,
so CI can run it with bare ``python3`` before any dependency install.
"""

from __future__ import annotations

import sys
from fnmatch import fnmatchcase
from pathlib import Path

# (name, root-level filename pattern or None, include everything under lab/)
ROOT_BATCHES: tuple[tuple[str, str], ...] = (
    ("a-l", "test_[a-l]*.py"),
    ("m-o", "test_[m-o]*.py"),
    ("p-z", "test_[p-z]*.py"),
)
LAB_BATCH = "lab"
LAB_DIR = "lab"


def batch_of(rel: Path) -> str | None:
    """Return the batch name a test file (relative to tests/) belongs to."""
    parts = rel.parts
    if len(parts) == 1:
        for name, pattern in ROOT_BATCHES:
            if fnmatchcase(parts[0], pattern):
                return name
        return None
    if parts[0] == LAB_DIR:
        return LAB_BATCH
    return None


def collect(tests_dir: Path) -> dict[str | None, list[str]]:
    groups: dict[str | None, list[str]] = {}
    for path in sorted(tests_dir.rglob("test_*.py")):
        rel = path.relative_to(tests_dir)
        groups.setdefault(batch_of(rel), []).append(rel.as_posix())
    return groups


def find_uncovered(tests_dir: Path) -> list[str]:
    """Sorted relative paths of every test_*.py (any depth) outside all batches."""
    return sorted(collect(Path(tests_dir)).get(None, []))


def main() -> int:
    tests_dir = Path(__file__).resolve().parent.parent / "tests"
    groups = collect(tests_dir)
    uncovered = sorted(groups.get(None, []))
    if uncovered:
        print("Test files not covered by any CI batch:")
        for rel in uncovered:
            print(f"  tests/{rel}")
        return 1
    for name in [n for n, _ in ROOT_BATCHES] + [LAB_BATCH]:
        print(f"{name}: {len(groups.get(name, []))} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
