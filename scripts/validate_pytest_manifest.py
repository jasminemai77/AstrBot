"""Validate an exact pytest node-ID manifest without executing tests."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


def read_nodes(manifest: Path) -> list[str]:
    """Read exact pytest node IDs from a manifest.

    Args:
        manifest: Manifest path to read.

    Returns:
        Non-comment, non-empty manifest lines in file order.
    """
    return [
        line.strip()
        for line in manifest.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def main() -> int:
    """Validate node uniqueness, collection, and skip markers."""
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest", type=Path)
    parser.add_argument(
        "--must-include",
        action="append",
        type=Path,
        default=[],
        help="Manifest whose exact nodes must be included (repeatable).",
    )
    args = parser.parse_args()
    if not args.manifest.is_file():
        print(f"manifest not found: {args.manifest}", file=sys.stderr)
        return 2
    nodes = read_nodes(args.manifest)
    if not nodes or len(nodes) != len(set(nodes)):
        print("manifest must be non-empty and contain no duplicate node IDs", file=sys.stderr)
        return 2
    if any("*" in node or "?" in node for node in nodes):
        print("manifest entries must be exact node IDs", file=sys.stderr)
        return 2
    required_union: set[str] = set()
    for required in args.must_include:
        if not required.is_file():
            print(f"required manifest not found: {required}", file=sys.stderr)
            return 2
        required_nodes = read_nodes(required)
        if len(required_nodes) != len(set(required_nodes)):
            print(f"required manifest contains duplicate node IDs: {required}", file=sys.stderr)
            return 2
        required_union.update(required_nodes)
    if required_union:
        missing = sorted(required_union.difference(nodes))
        extra = sorted(set(nodes).difference(required_union))
        if missing:
            print("manifest missing required node IDs:", file=sys.stderr)
            print("\n".join(missing), file=sys.stderr)
            return 2
        if extra:
            print("manifest contains node IDs outside required manifest union:", file=sys.stderr)
            print("\n".join(extra), file=sys.stderr)
            return 2
    result = subprocess.run(
        ["uv", "run", "pytest", *nodes, "--collect-only", "-q"],
        check=False,
        text=True,
    )
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
