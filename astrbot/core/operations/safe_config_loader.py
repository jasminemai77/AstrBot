"""Fail-closed, redacted validation for local private configuration."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import stat
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

TARGET_HASH_ALGORITHM = "SHA-256"
TARGET_NORMALIZATION_VERSION = "NUMERIC_DECIMAL_V1"


class ConfigCheckStatus(StrEnum):
    """Safe outcomes emitted by the private configuration validator."""

    CONFIG_VALID = "CONFIG_VALID"
    CONFIG_PARSE_FAILED = "CONFIG_PARSE_FAILED"
    CONFIG_NOT_FOUND = "CONFIG_NOT_FOUND"
    CONFIG_PERMISSION_UNSAFE = "CONFIG_PERMISSION_UNSAFE"


@dataclass(frozen=True, slots=True)
class SafeConfigCheck:
    """Redacted local configuration validation result."""

    status: ConfigCheckStatus
    whitelist_enabled: bool | None
    whitelist_entry_count: int | None
    whitelist_shape_valid: bool
    target_hash: str | None


class SafeConfigAuthorityReason(StrEnum):
    """Fixed, non-sensitive failure reasons for Authority-bound checks."""

    CONFIG_FILE_MISSING = "CONFIG_FILE_MISSING"
    CONFIG_PARSE_FAILED = "CONFIG_PARSE_FAILED"
    CONFIG_PERMISSION_UNSAFE = "CONFIG_PERMISSION_UNSAFE"
    WHITELIST_DISABLED = "WHITELIST_DISABLED"
    WHITELIST_COUNT_INVALID = "WHITELIST_COUNT_INVALID"
    WHITELIST_SHAPE_INVALID = "WHITELIST_SHAPE_INVALID"
    TARGET_NORMALIZATION_FAILED = "TARGET_NORMALIZATION_FAILED"
    AUTHORITY_TARGET_MISMATCH = "AUTHORITY_TARGET_MISMATCH"


@dataclass(frozen=True, slots=True)
class SafeConfigAuthorityCheck:
    """Redacted result for comparing private configuration with one Authority.

    This is the only result intended for review tooling. It deliberately omits
    the private target and both digest inputs.
    """

    config_status: str
    whitelist_enabled: bool | None
    whitelist_entry_count: int | None
    whitelist_shape_valid: bool
    target_hash_algorithm_valid: bool
    target_normalization_version_valid: bool
    authority_target_hash_matches_private_config: bool
    reason: SafeConfigAuthorityReason | None


def normalize_private_target_identifier(value: object) -> str:
    """Normalize one numeric private target without returning it to callers.

    Args:
        value: A numeric identifier represented as an integer or digit string.

    Returns:
        The canonical decimal representation used only by the hashing boundary.

    Raises:
        ValueError: If the value is not a canonicalizable numeric identifier.
    """

    if isinstance(value, bool):
        raise ValueError("TARGET_FORMAT_INVALID")
    raw = str(value).strip()
    if not raw or not raw.isascii() or not raw.isdigit():
        raise ValueError("TARGET_FORMAT_INVALID")
    normalized = str(int(raw))
    if not normalized:
        raise ValueError("TARGET_FORMAT_INVALID")
    return normalized


def compute_private_target_hash(real_target_identifier: object) -> str:
    """Return the versioned digest of one normalized private target.

    Args:
        real_target_identifier: The in-memory numeric target from private config.

    Returns:
        The only Gate 5B redacted target representation.

    Raises:
        ValueError: If the target cannot satisfy the frozen numeric format.
    """

    normalized = normalize_private_target_identifier(real_target_identifier)
    payload = f"{TARGET_NORMALIZATION_VERSION}:{normalized}".encode()
    return hashlib.sha256(payload).hexdigest()


def check_private_config(
    config_path: Path,
    *,
    permission_checker: Callable[[Path], bool] | None = None,
) -> SafeConfigCheck:
    """Validate only the safe shape of one private configuration file.

    No exception text, input fragment, field value, or configuration object is
    returned. Invalid input always produces a fail-closed status.

    Args:
        config_path: The local private configuration file to read.
        permission_checker: Optional test seam for the local permission check.

    Returns:
        A redacted status plus whitelist enablement, count, and shape only.
    """

    path = Path(config_path)
    try:
        if permission_checker is not None:
            permissions_safe = permission_checker(path)
        else:
            mode = path.stat().st_mode
            permissions_safe = os.access(path, os.R_OK) and (
                os.name == "nt" or not bool(mode & (stat.S_IWGRP | stat.S_IWOTH))
            )
        if not permissions_safe:
            return SafeConfigCheck(
                ConfigCheckStatus.CONFIG_PERMISSION_UNSAFE, None, None, False, None
            )
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return SafeConfigCheck(
            ConfigCheckStatus.CONFIG_NOT_FOUND, None, None, False, None
        )
    except (OSError, TypeError, ValueError, json.JSONDecodeError):
        return SafeConfigCheck(
            ConfigCheckStatus.CONFIG_PARSE_FAILED, None, None, False, None
        )
    settings = payload.get("platform_settings") if isinstance(payload, dict) else None
    if not isinstance(settings, dict):
        return SafeConfigCheck(
            ConfigCheckStatus.CONFIG_PARSE_FAILED, None, None, False, None
        )
    enabled = settings.get("enable_id_white_list")
    whitelist = settings.get("id_whitelist")
    if not isinstance(enabled, bool) or not isinstance(whitelist, list):
        return SafeConfigCheck(
            ConfigCheckStatus.CONFIG_PARSE_FAILED, None, None, False, None
        )
    shape_valid = all(
        isinstance(value, (str, int)) and str(value).strip().isdigit()
        for value in whitelist
    )
    target_hash = None
    if enabled and len(whitelist) == 1 and shape_valid:
        try:
            target_hash = compute_private_target_hash(whitelist[0])
        except ValueError:
            # Keep numeric shape separate from a failed normalization boundary
            # so the review-safe interface can return its fixed failure enum.
            target_hash = None
    return SafeConfigCheck(
        ConfigCheckStatus.CONFIG_VALID,
        enabled,
        len(whitelist),
        shape_valid,
        target_hash,
    )


def verify_private_config_authority(
    config_path: Path,
    *,
    expected_target_hash: str,
    expected_target_hash_algorithm: str,
    expected_target_normalization_version: str,
    permission_checker: Callable[[Path], bool] | None = None,
) -> SafeConfigAuthorityCheck:
    """Compare private target configuration with frozen Authority metadata.

    Args:
        config_path: Local private configuration path.
        expected_target_hash: Frozen Authority target digest.
        expected_target_hash_algorithm: Frozen Authority digest algorithm name.
        expected_target_normalization_version: Frozen target normalization version.
        permission_checker: Optional test seam for the local permission check.

    Returns:
        A redacted, fail-closed Authority comparison with no target or digest.
    """

    result = check_private_config(config_path, permission_checker=permission_checker)
    algorithm_valid = expected_target_hash_algorithm == TARGET_HASH_ALGORITHM
    normalization_valid = (
        expected_target_normalization_version == TARGET_NORMALIZATION_VERSION
    )
    if result.status is ConfigCheckStatus.CONFIG_NOT_FOUND:
        reason = SafeConfigAuthorityReason.CONFIG_FILE_MISSING
    elif result.status is ConfigCheckStatus.CONFIG_PERMISSION_UNSAFE:
        reason = SafeConfigAuthorityReason.CONFIG_PERMISSION_UNSAFE
    elif result.status is not ConfigCheckStatus.CONFIG_VALID:
        reason = SafeConfigAuthorityReason.CONFIG_PARSE_FAILED
    elif result.whitelist_enabled is not True:
        reason = SafeConfigAuthorityReason.WHITELIST_DISABLED
    elif result.whitelist_entry_count != 1:
        reason = SafeConfigAuthorityReason.WHITELIST_COUNT_INVALID
    elif not result.whitelist_shape_valid:
        reason = SafeConfigAuthorityReason.WHITELIST_SHAPE_INVALID
    elif result.target_hash is None:
        reason = SafeConfigAuthorityReason.TARGET_NORMALIZATION_FAILED
    elif (
        not algorithm_valid
        or not normalization_valid
        or not hmac.compare_digest(result.target_hash, expected_target_hash)
    ):
        reason = SafeConfigAuthorityReason.AUTHORITY_TARGET_MISMATCH
    else:
        reason = None
    return SafeConfigAuthorityCheck(
        config_status="CONFIG_VALID" if reason is None else "CONFIG_INVALID",
        whitelist_enabled=result.whitelist_enabled,
        whitelist_entry_count=result.whitelist_entry_count,
        whitelist_shape_valid=result.whitelist_shape_valid,
        target_hash_algorithm_valid=algorithm_valid,
        target_normalization_version_valid=normalization_valid,
        authority_target_hash_matches_private_config=reason is None,
        reason=reason,
    )
