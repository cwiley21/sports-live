"""Phase 13 static gates (plan 13-16): credential confinement, no purge route, no new dependency,
restricted spec, untracked live captures."""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PHASE_13_BASELINE = "462930f"  # Phase 13 start commit; not the Phase 11 baseline

KEY_ALLOWED = {
    "src/config/settings.py",
    "src/core/resilience.py",
    "src/providers/sportradar/__init__.py",
    "src/providers/sportradar/http.py",
    "src/sportradar/scheduling.py",
}
HEADER_ALLOWED = {"src/providers/sportradar/http.py", "src/core/resilience.py"}
URL_KEY_RES = (re.compile(r"api_key\s*="), re.compile(r"[?&]key="), re.compile(r"params\s*="))


def _code_lines(path: Path):
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.lstrip().startswith("#"):
            continue
        yield line


def _src_files():
    return sorted((ROOT / "src").rglob("*.py")) + [ROOT / "main.py"]


def _rel(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def _git(*args) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()


def test_api_key_setting_confined_to_allowed_modules():
    offenders = [_rel(p) for p in _src_files()
                 if _rel(p) not in KEY_ALLOWED and any("sportradar_api_key" in ln for ln in _code_lines(p))]
    assert offenders == []
    assert "src/api/admin/providers.py" not in KEY_ALLOWED
    for name in ("adapter", "parse", "teams"):
        assert not any("sportradar_api_key" in ln
                       for ln in _code_lines(ROOT / "src/providers/sportradar" / f"{name}.py"))
    for name in ("jobs", "values", "identity", "preview", "purge", "status", "trial"):
        assert not any("sportradar_api_key" in ln for ln in _code_lines(ROOT / "src/sportradar" / f"{name}.py"))
    assert not any("sportradar_api_key" in ln for ln in _code_lines(ROOT / "src/api/sportradar.py"))


def test_no_key_in_urls():
    files = list((ROOT / "src/providers/sportradar").glob("*.py")) + list((ROOT / "src/sportradar").glob("*.py"))
    assert files
    hits = [f"{_rel(p)}: {ln.strip()}" for p in files for ln in _code_lines(p)
            if any(rx.search(ln) for rx in URL_KEY_RES)]
    assert hits == []


def test_header_name_confined():
    offenders = [_rel(p) for p in (ROOT / "src").rglob("*.py")
                 if _rel(p) not in HEADER_ALLOWED and any("x-api-key" in ln.lower() for ln in _code_lines(p))]
    assert offenders == []


def test_no_http_purge_route():
    for path in list((ROOT / "src/api").rglob("*.py")) + [ROOT / "main.py"]:
        assert not any("purge_sportradar_data" in ln for ln in _code_lines(path)), path

    import main

    def paths(routes):
        for route in routes:
            yield getattr(route, "path", "") or ""
            yield from paths(getattr(route, "routes", ()) or ())
    assert [p for p in paths(main.app.routes) if "purge" in p.lower()] == []
    assert [r for r in main.app.openapi()["paths"] if "purge" in r.lower()] == []


def test_no_new_dependency_since_phase_start():
    from tests._dependency_gate import unapproved_new_dependencies

    assert unapproved_new_dependencies(PHASE_13_BASELINE) == set()


def test_no_vendor_sdk_imports():
    sdk = re.compile(r"^\s*(import|from)\s+(anthropic|openai|sportradar)\b")
    offenders = [_rel(p) for p in _src_files() if any(sdk.match(ln) for ln in _code_lines(p))]
    assert offenders == []


def test_live_captures_untracked_and_ignored():
    assert _git("ls-files", "tests/fixtures/sportradar/_live") == ""
    assert "tests/fixtures/sportradar/_live/" in (ROOT / ".gitignore").read_text(encoding="utf-8")


def test_fixture_notice_declares_hand_written():
    assert "hand-written" in (ROOT / "tests/fixtures/sportradar/NOTICE.md").read_text(encoding="utf-8")


def test_no_fixture_modules_in_src():
    assert [_rel(p) for p in (ROOT / "src").rglob("*") if "fixture" in p.name.lower()
            and "__pycache__" not in p.parts] == []


def test_sportradar_spec_is_restricted_and_never_routes_scores():
    from src.providers import capabilities, registry
    from src.providers.base import SCORES

    registry.ensure_loaded()
    spec = registry.get_provider("sportradar")
    assert spec.access_class == "restricted"
    assert SCORES not in spec.capabilities
    for sport in ("nba", "nfl"):
        assert "sportradar" not in {s.key for s in capabilities.routes_for(sport, SCORES)}
        assert "sportradar" not in capabilities.route_keys(sport, SCORES)


def test_sportradar_disabled_by_default(monkeypatch):
    for name in ("SPORTRADAR_ENABLED", "SPORTRADAR_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    from src.config.settings import Settings

    assert Settings(_env_file=None).sportradar_enabled is False
