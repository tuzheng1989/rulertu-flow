"""Print one complete UTF-8 role contract from the same checkout or marketplace."""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys

VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")


def subagents_root(plugin: Path, version: str | None) -> Path:
    if plugin.name == "rulertu-flow":
        if version is not None:
            raise ValueError("--version applies only to a marketplace cache")
        return plugin.parent / "subagents"

    if plugin.parent.name != "rulertu-flow":
        raise ValueError(f"unknown rulertu-flow layout: {plugin}")
    cache = plugin.parent.parent / "subagents"
    if version is not None:
        if not VERSION.fullmatch(version):
            raise ValueError("--version must be X.Y.Z")
        return cache / version

    versions = [p for p in cache.iterdir() if VERSION.fullmatch(p.name) and p.is_dir()]
    if not versions:
        raise ValueError(f"no subagents X.Y.Z directory under {cache}")
    return max(versions, key=lambda p: tuple(map(int, p.name.split("."))))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=("planner", "executor", "auditor"))
    parser.add_argument("--version", help="active subagents cache version (X.Y.Z)")
    args = parser.parse_args()
    try:
        root = subagents_root(Path(__file__).resolve().parents[1], args.version)
        path = root / "references" / "roles" / f"{args.role}.md"
        contract = path.read_text(encoding="utf-8-sig")
        if not contract.strip():
            raise ValueError(f"empty contract: {path}")
    except (OSError, ValueError) as exc:
        print(f"Cannot load subagents:{args.role}: {exc}", file=sys.stderr)
        return 1
    sys.stdout.buffer.write(contract.encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
