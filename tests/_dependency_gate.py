"""Shared helper for the per-phase "no new dependency" gates.

The gates used to fail on any byte change to pyproject.toml/uv.lock. They now compare dependency
*names* against the phase baseline and allow only additions the user explicitly approved later.
"""
import re
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

# Dependencies the user approved after these phases closed. Add a name here only with user sign-off.
APPROVED_LATER = {
    "pandas",  # approved 2026-11-13 (kept for Phase 15 analytics)
    "scikit-learn",  # approved 2026-11-17 for Phase 15 (ML pipelines; see 15-RESEARCH.md)
    "lightgbm",  # approved 2026-11-21, 15.1-13 legitimacy check; PyPI repo github.com/lightgbm-org/LightGBM
    "pyarrow",  # approved 2026-11-21, 15.1-27 legitimacy check; Apache Arrow, github.com/apache/arrow
}


def _names(pyproject_text: str) -> set[str]:
    data = tomllib.loads(pyproject_text)
    specs = list(data.get("project", {}).get("dependencies", []))
    for group in data.get("dependency-groups", {}).values():
        specs.extend(s for s in group if isinstance(s, str))
    return {re.split(r"[\s\[<>=!~;]", s.strip(), maxsplit=1)[0].lower().replace("_", "-") for s in specs}


def new_dependencies_since(baseline: str) -> set[str]:
    # The public export has a fresh history, so the private phase baselines do not exist there.
    present = subprocess.run(["git", "cat-file", "-e", f"{baseline}^{{commit}}"], cwd=ROOT,
                             capture_output=True).returncode == 0
    if not present:
        pytest.skip(f"baseline commit {baseline} is not in this repository's history")
    old = subprocess.run(["git", "show", f"{baseline}:pyproject.toml"], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout
    current = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    return _names(current) - _names(old)


def unapproved_new_dependencies(baseline: str) -> set[str]:
    return new_dependencies_since(baseline) - APPROVED_LATER
