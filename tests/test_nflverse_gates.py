"""Phase 12 static gates (plan 12-23): FTN isolation, no pressure metric, credit text, pins shipped."""
import ast
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Participation is FTN-derived (was_pressure is CC BY-SA from 2023) so it gets the same fence. The word
# boundary keeps the setting name nflverse_participation_enabled out of the match.
FTN_RE = re.compile(r"NflverseFtnPlay|nflverse_ftn_plays|n_blitzers|NflverseParticipation|\bnflverse_participation\b")
FTN_ALLOWED = {
    "src/models.py",
    "src/nflverse/load.py",
    "src/nflverse/rollup.py",
    "src/nflverse/parse.py",
    "src/nflverse/columns.py",
    "src/nflverse/jobs.py",
    # Phase 22: aggregate-only consumer (rusher-count buckets); no FTN row or field leaves it (D-09).
    # Exempt from the name scan only: test_spatial_queries_ftn_statements_are_aggregates checks the property.
    "src/analytics/nfl/spatial_queries.py",
}
AGGREGATE_ONLY = {"src/analytics/nfl/spatial_queries.py"}
SPATIAL = ROOT / "src/analytics/nfl/spatial_queries.py"
# The only FTN / participation columns a SELECT list in spatial_queries may name, and why.
# Phase 25 (NFLV-04): starting_hash / n_defense_box appear only inside SUM/AVG/COUNT in _charting.
# Phase 25.1 (COV-01): pa.defense_coverage_type, pa.number_of_pass_rushers and pa.defense_man_zone_type
# appear in the SELECT list only as GROUP BY keys next to COUNT/SUM aggregates (owner approved 2026-12-01, D-8).
FTN_SELECT_ALLOWED = {"f.n_pass_rushers", "pa.was_pressure", "pa.route", "f.starting_hash", "f.n_defense_box",
                      "pa.defense_coverage_type", "pa.number_of_pass_rushers", "pa.defense_man_zone_type"}
_GUARDED_TABLES = ("nflverse_ftn_plays", "nflverse_participation")
_AGG = re.compile(r"^\s*(COALESCE\(\s*)?(COUNT|SUM|MAX|MIN|AVG)\(", re.I)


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
            if path.relative_to(ROOT).as_posix() in AGGREGATE_ONLY:
                continue
            assert not any(FTN_RE.search(line) for line in _code_lines(path)), path


def _sql_statements(tree: ast.Module, consts: dict):
    """Every string literal / f-string that starts a SELECT, with {names} resolved from module constants."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = node.value
        elif isinstance(node, ast.JoinedStr):
            text = "".join(v.value if isinstance(v, ast.Constant) else "{" + ast.unparse(v.value) + "}"
                           for v in node.values)
        else:
            continue
        if re.match(r"\s*SELECT\b", text):
            yield re.sub(r"\{(\w+)\}", lambda m: consts.get(m.group(1), "{" + m.group(1) + "}"), text)


def _split_top_level(select_list: str) -> list:
    items, depth, cur = [], 0, ""
    for ch in select_list:
        depth += (ch == "(") - (ch == ")")
        if ch == "," and depth == 0:
            items.append(cur)
            cur = ""
        else:
            cur += ch
    return items + [cur]


def _norm_sql(expr: str) -> str:
    return re.sub(r"\s+", "", expr).lower()


def _group_by_keys(stmt: str, cores: list, aliases: dict) -> set:
    """Normalised GROUP BY keys of a statement, with ordinals and SELECT aliases resolved."""
    m = re.search(r"\bGROUP BY\b(.*?)(?:\bORDER BY\b|\bHAVING\b|\bLIMIT\b|$)", stmt, re.I | re.S)
    assert m, stmt
    keys = set()
    for raw in _split_top_level(m.group(1)):
        raw = raw.strip()
        if re.fullmatch(r"\d+", raw):
            idx = int(raw)
            assert 1 <= idx <= len(cores), f"GROUP BY ordinal {idx} out of range: {stmt}"
            keys.add(_norm_sql(cores[idx - 1]))
        elif raw.lower() in aliases:
            keys.add(_norm_sql(aliases[raw.lower()]))
        else:
            keys.add(_norm_sql(raw))
    return keys


def test_spatial_queries_ftn_statements_are_aggregates():
    """Targeted replacement for the whole-file exemption: every SQL statement in spatial_queries that
    touches nflverse_ftn_plays / nflverse_participation (directly or through the _FROM join) is an
    aggregate. A SELECT-list item is a COUNT/SUM/MAX aggregate, a literal, or a GROUP BY key; no raw
    FTN/participation column or play/game id is selected, and only allow-listed columns are named."""
    src = SPATIAL.read_text(encoding="utf-8")
    tree = ast.parse(src)
    import importlib

    mod = importlib.import_module("src.analytics.nfl.spatial_queries")
    consts = {k: v for k, v in vars(mod).items() if isinstance(v, str)}  # _FROM, _BASE, _BUCKET_CASE...
    checked = 0
    for stmt in _sql_statements(tree, consts):
        if not any(t in stmt for t in _GUARDED_TABLES):
            continue
        checked += 1
        head = re.split(r"\s+FROM\s|\{_FROM\}|\{_BASE\}", stmt, maxsplit=1)[0]
        select_list = re.sub(r"^\s*SELECT\s+", "", head, flags=re.I)
        items = _split_top_level(select_list)
        has_group = re.search(r"\bGROUP BY\b", stmt, re.I) is not None
        named = set(re.findall(r"\b(?:f|pa)\.\w+", select_list))
        assert named <= FTN_SELECT_ALLOWED, (stmt, named - FTN_SELECT_ALLOWED)
        assert not re.search(r"\b(?:f|pa)\.(?:play_id|game_id|nflverse_game_id)\b", select_list), stmt
        cores, aliases = [], {}
        for item in items:
            m = re.match(r"^(.*?)(?:\s+AS\s+(\w+))?\s*$", item.strip(), re.I | re.S)
            core = m.group(1).strip()
            cores.append(core)
            if m.group(2):
                aliases[m.group(2).lower()] = core
        group_keys = _group_by_keys(stmt, cores, aliases) if has_group else set()
        for core in cores:
            if _AGG.match(core) or re.fullmatch(r"\d+", core):
                continue
            # a bare expression: only legal as a GROUP BY key (rusher-count bucket, route label)
            assert has_group, f"non-aggregate SELECT item without GROUP BY: {core!r}"
            assert _norm_sql(core) in group_keys, f"SELECT item is not a GROUP BY key: {core!r} in {stmt}"
        if has_group:
            assert any(_AGG.match(c) for c in cores), stmt
    assert checked >= 3  # pass-rush grouping, participation existence check, routes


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
