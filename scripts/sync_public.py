#!/usr/bin/env python3
"""Export the private repo at a ref and mirror it into a separate public clone.

This script only writes files inside the public clone (everything except its .git).
It never initialises a repository, stages, commits, pushes or creates remotes, and
never modifies the private repo. The owner reviews `git diff` in the clone and does
the commit and push by hand.
"""
from __future__ import annotations

import argparse
import filecmp
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _files(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


def check_clone(dst: Path, repo_root: Path = REPO) -> None:
    dst = dst.resolve()
    repo_root = repo_root.resolve()
    if dst == repo_root or repo_root in dst.parents:
        raise ValueError("target is the private repo or inside it")
    if dst in repo_root.parents:
        raise ValueError("target contains the private repo")
    if not (dst / ".git").exists():
        raise ValueError(f"target {dst} has no .git directory (clone the empty public repo first)")


def mirror(src: Path, dst: Path, dry_run: bool = False, repo_root: Path = REPO) -> dict:
    """Make dst identical to src except dst/.git. Returns added/changed/deleted counts."""
    src, dst = Path(src).resolve(), Path(dst).resolve()
    check_clone(dst, repo_root)
    src_files = _files(src)
    dst_files = {f for f in _files(dst) if not (f == ".git" or f.startswith(".git/"))}
    added = sorted(src_files - dst_files)
    deleted = sorted(dst_files - src_files)
    changed = sorted(f for f in src_files & dst_files
                     if not filecmp.cmp(src / f, dst / f, shallow=False))
    if not dry_run:
        for f in deleted:
            (dst / f).unlink()
        for f in added + changed:
            target = dst / f
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src / f, target)
        # prune now-empty directories (never .git)
        for d in sorted((p for p in dst.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
            rel = d.relative_to(dst).as_posix()
            if rel == ".git" or rel.startswith(".git/"):
                continue
            if not any(d.iterdir()):
                d.rmdir()
    return {"added": len(added), "changed": len(changed), "deleted": len(deleted)}


def _git(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, text=True, capture_output=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clone", required=True, type=Path, help="path to the public repo clone")
    ap.add_argument("--ref", default="master", help="private repo ref to export (default master)")
    ap.add_argument("--dry-run", action="store_true", help="report counts without changing the clone")
    args = ap.parse_args(argv)

    clone = args.clone.resolve()
    try:
        check_clone(clone)
    except ValueError as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        return 2
    mine = _git("remote", "get-url", "origin", cwd=REPO).stdout.strip()
    theirs = _git("-C", str(clone), "remote", "get-url", "origin").stdout.strip()
    if mine and theirs and mine == theirs:
        print("REFUSED: the clone has the same origin as the private repo", file=sys.stderr)
        return 2

    with tempfile.TemporaryDirectory(prefix="nfl_public_export_") as tmp:
        out = Path(tmp) / "export"
        r = subprocess.run([sys.executable, str(REPO / "scripts" / "export_public.py"),
                            "--out", str(out), "--ref", args.ref])
        if r.returncode != 0:
            print(f"ABORT: export_public.py exited {r.returncode}; fix the findings and re-run", file=sys.stderr)
            return r.returncode
        manifest = out.parent / f"{out.name}.manifest.json"
        counts = mirror(out, clone, dry_run=args.dry_run)
        short = _git("rev-parse", "--short", "--verify", f"{args.ref}^{{commit}}", cwd=REPO).stdout.strip()
        label = "dry-run" if args.dry_run else "mirrored"
        print(f"{label}: added {counts['added']}, changed {counts['changed']}, deleted {counts['deleted']}")
        print(f"manifest (temporary, removed on exit): {manifest}")
        print(f"suggested commit message: Sync from {short}")
        st = _git("-C", str(clone), "status", "--short").stdout.strip().splitlines()
        print(f"clone status: {len(st)} changed path(s)")
        for line in st[:20]:
            print(f"  {line}")
    print("Next (owner, manual): review `git diff` in the clone, then commit and push yourself.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
