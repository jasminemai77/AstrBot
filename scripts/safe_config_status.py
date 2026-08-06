"""Print a fail-closed, redacted status for one local AstrBot config file."""

from __future__ import annotations

import argparse
from pathlib import Path

from astrbot.core.operations.safe_config_loader import check_private_config


def emit_safe_config_status(config_path: Path) -> int:
    """Emit only fixed, non-sensitive configuration status fields.

    Args:
        config_path: The private configuration file to validate.

    Returns:
        Zero when the configuration shape is valid, otherwise one.
    """

    result = check_private_config(config_path)
    enabled = (
        "UNKNOWN"
        if result.whitelist_enabled is None
        else str(result.whitelist_enabled).lower()
    )
    count = (
        "UNKNOWN"
        if result.whitelist_entry_count is None
        else str(result.whitelist_entry_count)
    )
    print(f"config_status={result.status.value}")
    print(f"whitelist_enabled={enabled}")
    print(f"whitelist_entry_count={count}")
    print(f"whitelist_shape_valid={str(result.whitelist_shape_valid).lower()}")
    print("sensitive_plaintext_emitted=false")
    return 0 if result.status.value == "CONFIG_VALID" else 1


def main() -> int:
    """Run the safe status command without exposing parser exceptions.

    Returns:
        The fail-closed status code from :func:`emit_safe_config_status`.
    """

    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--config", type=Path, default=Path("data/cmd_config.json"))
    args, _ = parser.parse_known_args()
    try:
        return emit_safe_config_status(args.config)
    except Exception:
        print("config_status=CONFIG_PARSE_FAILED")
        print("whitelist_enabled=UNKNOWN")
        print("whitelist_entry_count=UNKNOWN")
        print("whitelist_shape_valid=false")
        print("sensitive_plaintext_emitted=false")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
