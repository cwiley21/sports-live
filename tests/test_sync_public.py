import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("sync_public_under_test", ROOT / "scripts" / "sync_public.py")
mod = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(mod)


def _tree(root: Path, files: dict):
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)


def test_mirror_makes_dst_identical_and_keeps_git(tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    _tree(src, {"a.txt": "new", "sub/b.txt": "b"})
    _tree(dst, {"a.txt": "old", "stale.txt": "x", "olddir/z.txt": "z", ".git/HEAD": "ref"})
    counts = mod.mirror(src, dst, repo_root=tmp_path / "private")
    assert counts == {"added": 1, "changed": 1, "deleted": 2}
    assert (dst / "a.txt").read_text() == "new" and (dst / "sub/b.txt").exists()
    assert not (dst / "stale.txt").exists() and not (dst / "olddir").exists()
    assert (dst / ".git/HEAD").read_text() == "ref"


def test_mirror_refuses_bad_targets(tmp_path):
    src = tmp_path / "src"
    _tree(src, {"a.txt": "a"})
    nogit = tmp_path / "nogit"
    nogit.mkdir()
    with pytest.raises(ValueError, match="no .git"):
        mod.mirror(src, nogit, repo_root=tmp_path / "private")
    private = tmp_path / "private"
    (private / ".git").mkdir(parents=True)
    with pytest.raises(ValueError):
        mod.mirror(src, private, repo_root=private)
    inner = private / "inner"
    (inner / ".git").mkdir(parents=True)
    with pytest.raises(ValueError):
        mod.mirror(src, inner, repo_root=private)


def test_dry_run_changes_nothing(tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    _tree(src, {"a.txt": "new", "n.txt": "n"})
    _tree(dst, {"a.txt": "old", "stale.txt": "x", ".git/HEAD": "ref"})
    counts = mod.mirror(src, dst, dry_run=True, repo_root=tmp_path / "private")
    assert counts == {"added": 1, "changed": 1, "deleted": 1}
    assert (dst / "a.txt").read_text() == "old" and (dst / "stale.txt").exists()
    assert not (dst / "n.txt").exists()
