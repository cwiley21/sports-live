"""Static scan: provider, linking, analytics, jobs and settlement-compare code never write the
settlement tables (games, player_game_stats, team_game_stats, predictions). Ruling 13.

Documented limit: attribute assignment on a loaded model instance (obj.home_score = 1) is not
scanned; only constructors, update/delete/insert constructs targeting the models, and SQL text.
"""
import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
# Phases 12-14 add files under src/providers/<name>/, src/analytics/metrics/, src/analytics/ and
# src/jobs/; src/providers/espn is excluded (ESPN reads; ESPN ingest lives in src/ingest).
SCANNED_PACKAGES = ("src/providers", "src/linking", "src/analytics", "src/jobs", "src/settlement")
EXCLUDED_DIRS = ("src/providers/espn",)

MODELS = {"Game", "PlayerGameStat", "TeamGameStat", "Prediction"}
_SQL_WRITE = re.compile(r"(?i)(insert\s+into|update|delete\s+from)\s+(games|player_game_stats|team_game_stats|predictions)\b")
_WRITE_FUNCS = {"insert", "update", "delete"}


def _name(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def scan_source(source: str) -> list:
    """Findings (strings) for forbidden writes in `source`."""
    findings = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call):
            fname = _name(node.func)
            if fname in MODELS:
                findings.append(f"line {node.lineno}: constructor {fname}(")
            if fname in _WRITE_FUNCS:
                if isinstance(node.func, ast.Name) and node.args and _name(node.args[0]) in MODELS:
                    findings.append(f"line {node.lineno}: {fname}({_name(node.args[0])})")
                elif isinstance(node.func, ast.Attribute):
                    targets = {_name(n) for n in ast.walk(node.func.value)} & MODELS
                    if targets:
                        findings.append(f"line {node.lineno}: .{fname}( on {sorted(targets)}")
                    elif node.args and _name(node.args[0]) in MODELS:
                        findings.append(f"line {node.lineno}: .{fname}({_name(node.args[0])})")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if _SQL_WRITE.search(node.value):
                findings.append(f"line {node.lineno}: SQL text writes a settlement table")
    return findings


def scanned_files() -> list:
    files = []
    for package in SCANNED_PACKAGES:
        for path in sorted((ROOT / package).rglob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            if any(rel.startswith(excluded + "/") for excluded in EXCLUDED_DIRS):
                continue
            files.append(rel)
    return files


def test_scanner_flags_forbidden_writes():
    assert scan_source("g = Game(espn_id='1')")
    assert scan_source("db.execute('UPDATE games SET state = 1')")
    assert scan_source("db.query(Prediction).filter(x).update({'is_correct': True})")
    assert scan_source("db.query(PlayerGameStat).delete()")
    assert scan_source("stmt = update(TeamGameStat).values(a=1)")
    assert scan_source("stmt = insert(Game).values(a=1)")
    assert scan_source("text('delete from predictions where id = 1')")
    assert scan_source("text('INSERT INTO player_game_stats (id) VALUES (1)')")
    # reads and unrelated writes are fine
    assert scan_source("rows = db.query(Game).filter(Game.state == 'post').all()") == []
    assert scan_source("rows = db.execute(select(Game)).scalars()") == []
    assert scan_source("d = {}; d.update({'a': 1}); db.query(Other).update({})") == []
    assert scan_source("text('UPDATE provider_jobs SET status = 1')") == []


def test_scan_covers_expected_files():
    files = scanned_files()
    for expected in ("src/linking/service.py", "src/analytics/store.py", "src/jobs/runner.py",
                     "src/settlement/policy.py"):
        assert expected in files
    assert not any(f.startswith("src/providers/espn/") for f in files)
    assert "src/providers/odds_api/__init__.py" in files


@pytest.mark.parametrize("rel", scanned_files())
def test_no_provider_module_writes_settlement_tables(rel):
    source = (ROOT / rel).read_text(encoding="utf-8")
    assert scan_source(source) == [], rel
