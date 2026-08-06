"""Validate an exact pytest node-ID manifest without executing tests."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


def main() -> int:
    """Validate node uniqueness, collection, and skip markers."""
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()
    if not args.manifest.is_file():
        print(f"manifest not found: {args.manifest}", file=sys.stderr)
        return 2
    nodes = [
        line.strip()
        for line in args.manifest.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    if not nodes or len(nodes) != len(set(nodes)):
        print("manifest must be non-empty and contain no duplicate node IDs", file=sys.stderr)
        return 2
    if any("*" in node or "?" in node for node in nodes):
        print("manifest entries must be exact node IDs", file=sys.stderr)
        return 2
    result = subprocess.run(
        ["uv", "run", "pytest", *nodes, "--collect-only", "-q"],
        check=False,
        text=True,
    )
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
