"""Read-only, project-scoped knowledge inventory. Emit paths, never matching lines."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

SKIP = {".git", ".worktrees", ".flow", ".scratch", ".venv", "node_modules",
        "__pycache__", ".cache", ".pytest_cache", "dist", "build", "memories", "memories_v2"}
RULES = {"AGENT.md", "AGENTS.md", "AGENTS.override.md", "CLAUDE.md", "GEMINI.md"}
DOCS = {".md", ".mdx", ".rst", ".adoc"}
INDEXES = {"plugin.json", "marketplace.json", "evals.json", "trigger-eval.json", "hooks.json"}


def git(root: Path, *args: str) -> bytes:
    return subprocess.run(["git", "--no-optional-locks", "-C", str(root), *args],
                          check=True, capture_output=True).stdout


def paths(root: Path, *args: str) -> set[str]:
    data = git(root, *args, "-z", "--", ".")
    return {s.decode("utf-8", errors="surrogateescape") for s in data.split(b"\0") if s}


def excluded(path: Path) -> bool:
    return bool(SKIP.intersection(path.parts)) or path.name.startswith(".env")


def linked(path: Path) -> bool:
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def walk(root: Path, skipped: set[str]) -> set[str]:
    files = set()
    for parent, dirs, names in os.walk(root, onerror=lambda e: skipped.add(str(e.filename))):
        folder = Path(parent)
        for name in dirs.copy():
            child = folder / name
            if name in SKIP or linked(child) or (child / ".git").exists():
                dirs.remove(name)
                skipped.add(child.relative_to(root).as_posix())
        files.update((folder / n).relative_to(root).as_posix() for n in names)
    return files


def inventory(root: Path, base: str | None = None, terms: tuple[str, ...] = (),
              full: bool = False) -> dict:
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("project root must be a directory")
    skipped: set[str] = set()
    changed: set[str] = set()
    revision = None
    tracked = any((p / ".git").exists() for p in (root, *root.parents))
    if tracked:
        files = paths(root, "ls-files", "--cached", "--others", "--exclude-standard")
        if base or git(root, "rev-parse", "--revs-only", "HEAD"):
            revision = git(root, "rev-parse", "--verify", "--end-of-options",
                           (base or "HEAD") + "^{commit}").decode().strip()
            changed = paths(root, "diff", "--name-only", "--no-renames", "--relative",
                            "--no-ext-diff", revision)
        else:
            changed = files.copy()  # unborn branch
        changed |= paths(root, "ls-files", "--others", "--exclude-standard")
    elif base:
        raise ValueError("--base requires a Git worktree")
    else:
        files = walk(root, skipped)
    changed = {name for name in changed if not excluded(Path(name))}
    seeds = set(terms)
    for name in changed:
        path = Path(name)
        seeds.add(name)
        if path.name in {"SKILL.md", "plugin.json"}:
            seeds.add(path.parent.parent.name if path.name == "plugin.json" else path.parent.name)
        elif path.suffix not in DOCS and path.name not in INDEXES and len(path.stem) >= 4:
            seeds.add(path.name)
            if "_" in path.stem or "-" in path.stem:
                seeds.add(path.stem)
    needles = [s.casefold() for s in seeds if s.strip()]
    rules, current, history, matches = [], [], [], []
    for name in sorted(files):
        rel = Path(name)
        if excluded(rel) or (rel.suffix.lower() not in DOCS and rel.name not in INDEXES):
            continue
        file = root / rel
        if (linked(file) or not file.resolve().is_relative_to(root) or not file.is_file()
                or any(linked(root / part) for part in rel.parents if part.parts)):
            skipped.add(name)
            continue
        rule = file.name in RULES or "rules" in rel.parts
        if rule:
            rules.append(name)
        hit = False
        if needles:
            try:
                if file.stat().st_size > 1024 * 1024:
                    skipped.add(name)
                else:
                    content = file.read_text(encoding="utf-8").casefold()
                    hit = any(term in content for term in needles)
            except (OSError, UnicodeError):
                skipped.add(name)
        if hit:
            matches.append(name)
        if full or not tracked or hit or rule or name in changed or name == "README.md":
            historical = file.stem.upper() == "CHANGELOG" or any(
                p in {"plans", "archive", "history"} for p in rel.parts[:-1])
            (history if historical else current).append(name)
    return {"git": tracked, "base": revision, "changed": sorted(changed),
            "rules": rules, "current_candidates": current, "history_candidates": history,
            "matches": matches, "skipped": sorted(skipped)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--base")
    parser.add_argument("--term", action="append", default=[])
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args()
    try:
        result = inventory(args.root, args.base, tuple(args.term), args.all)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"inventory failed: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
