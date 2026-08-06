"""Redaction and fail-closed tests for the private configuration validator."""

import json
from pathlib import Path

import pytest

import astrbot.core.operations.safe_config_loader as safe_config_loader
from astrbot.core.operations.safe_config_loader import (
    ConfigCheckStatus,
    check_private_config,
    compute_private_target_hash,
    normalize_private_target_identifier,
    verify_private_config_authority,
)


def test_invalid_json_never_echoes_input_or_secret(capsys, tmp_path: Path) -> None:
    """Invalid JSON returns only a safe status without writing input to streams."""

    config = tmp_path / "private.json"
    config.write_text('{"api_key":"not-a-real-secret"', encoding="utf-8")

    result = check_private_config(config)
    captured = capsys.readouterr()

    assert result.status is ConfigCheckStatus.CONFIG_PARSE_FAILED
    assert captured.out == ""
    assert captured.err == ""
    assert "not-a-real-secret" not in repr(result)


def test_safe_loader_returns_only_whitelist_shape(tmp_path: Path) -> None:
    """Valid input exposes no member, only enablement, count, and shape."""

    config = tmp_path / "private.json"
    config.write_text(
        '{"platform_settings":{"enable_id_white_list":true,"id_whitelist":["1234"]}}',
        encoding="utf-8",
    )

    result = check_private_config(config)

    assert result.status is ConfigCheckStatus.CONFIG_VALID
    assert result.whitelist_enabled is True
    assert result.whitelist_entry_count == 1
    assert result.whitelist_shape_valid is True
    assert "1234" not in repr(result)
    assert result.target_hash == compute_private_target_hash("1234")


def test_target_hash_uses_only_normalized_private_numeric_identifier() -> None:
    """Numeric strings and integers share one target digest without alias support."""

    assert normalize_private_target_identifier(" 001234 ") == "1234"
    assert compute_private_target_hash("001234") == compute_private_target_hash(1234)
    with pytest.raises(ValueError, match="TARGET_FORMAT_INVALID"):
        compute_private_target_hash("limited_target_01")
    with pytest.raises(ValueError, match="TARGET_FORMAT_INVALID"):
        compute_private_target_hash(True)


def test_invalid_or_non_single_whitelist_has_no_target_hash(tmp_path: Path) -> None:
    """Unsafe target shapes fail closed without returning a private digest."""

    config = tmp_path / "private.json"
    config.write_text(
        '{"platform_settings":{"enable_id_white_list":true,"id_whitelist":["1234","5678"]}}',
        encoding="utf-8",
    )

    result = check_private_config(config)

    assert result.status is ConfigCheckStatus.CONFIG_VALID
    assert result.whitelist_entry_count == 2
    assert result.target_hash is None


@pytest.mark.parametrize(
    ("enabled", "whitelist"),
    [
        (False, ["1234"]),
        (True, ["not-numeric"]),
    ],
)
def test_disabled_or_malformed_whitelist_cannot_produce_target_hash(
    tmp_path: Path, enabled: bool, whitelist: list[str]
) -> None:
    """Only one enabled numeric target can cross the safe digest boundary."""

    config = tmp_path / "private.json"
    config.write_text(
        json.dumps(
            {
                "platform_settings": {
                    "enable_id_white_list": enabled,
                    "id_whitelist": whitelist,
                }
            }
        ),
        encoding="utf-8",
    )

    result = check_private_config(config)

    assert result.status is ConfigCheckStatus.CONFIG_VALID
    assert result.target_hash is None


def test_unsafe_permission_and_missing_config_fail_closed(tmp_path: Path) -> None:
    """Permission and absence errors expose neither input nor a config object."""

    config = tmp_path / "private.json"
    config.write_text("{}", encoding="utf-8")

    unsafe = check_private_config(config, permission_checker=lambda _: False)
    missing = check_private_config(tmp_path / "missing.json")

    assert unsafe.status is ConfigCheckStatus.CONFIG_PERMISSION_UNSAFE
    assert missing.status is ConfigCheckStatus.CONFIG_NOT_FOUND
    assert unsafe.whitelist_entry_count is None
    assert missing.whitelist_enabled is None


def test_config_error_cannot_activate_campaign_or_platform_boundary(
    tmp_path: Path,
) -> None:
    """A parse failure has no campaign, request, mode, or platform side effect."""

    config = tmp_path / "private.json"
    config.write_text("not-json", encoding="utf-8")

    result = check_private_config(config)

    assert result.status is ConfigCheckStatus.CONFIG_PARSE_FAILED
    assert result.whitelist_enabled is None
    assert result.whitelist_entry_count is None


def test_authority_checker_returns_only_redacted_match_fields(
    capsys, tmp_path: Path
) -> None:
    """Authority comparison never returns a target or either digest input."""

    target = "1234"
    config = tmp_path / "private.json"
    config.write_text(
        '{"platform_settings":{"enable_id_white_list":true,"id_whitelist":["1234"]}}',
        encoding="utf-8",
    )

    result = verify_private_config_authority(
        config,
        expected_target_hash=compute_private_target_hash(target),
        expected_target_hash_algorithm="SHA-256",
        expected_target_normalization_version="NUMERIC_DECIMAL_V1",
    )
    captured = capsys.readouterr()

    assert result.config_status == "CONFIG_VALID"
    assert result.authority_target_hash_matches_private_config is True
    assert not hasattr(result, "target_hash")
    assert target not in repr(result)
    assert compute_private_target_hash(target) not in repr(result)
    assert captured.out == ""
    assert captured.err == ""


def test_authority_checker_redacts_secret_bearing_parse_failure(
    capsys, tmp_path: Path
) -> None:
    """A malformed private file fails closed without exposing its contents."""

    secret = "not-a-real-secret"
    config = tmp_path / "private.json"
    config.write_text('{"token":"not-a-real-secret"', encoding="utf-8")

    result = verify_private_config_authority(
        config,
        expected_target_hash="0" * 64,
        expected_target_hash_algorithm="SHA-256",
        expected_target_normalization_version="NUMERIC_DECIMAL_V1",
    )
    captured = capsys.readouterr()

    assert result.config_status == "CONFIG_INVALID"
    assert result.authority_target_hash_matches_private_config is False
    assert result.reason is not None
    assert secret not in repr(result)
    assert secret not in captured.out
    assert secret not in captured.err


def test_authority_checker_fails_closed_for_non_single_or_mismatched_target(
    tmp_path: Path,
) -> None:
    """Unsafe shapes and Authority mismatch expose only fixed failure reasons."""

    config = tmp_path / "private.json"
    config.write_text(
        '{"platform_settings":{"enable_id_white_list":true,"id_whitelist":["1234","5678"]}}',
        encoding="utf-8",
    )

    result = verify_private_config_authority(
        config,
        expected_target_hash="0" * 64,
        expected_target_hash_algorithm="SHA-256",
        expected_target_normalization_version="NUMERIC_DECIMAL_V1",
    )

    assert result.config_status == "CONFIG_INVALID"
    assert result.authority_target_hash_matches_private_config is False
    assert result.reason is not None


def test_authority_checker_redacts_mismatch_digest_and_uses_fixed_reason(
    capsys, tmp_path: Path
) -> None:
    """A target mismatch has no target or digest in the observable result."""

    target = "1234"
    expected_hash = "0" * 64
    config = tmp_path / "private.json"
    config.write_text(
        '{"platform_settings":{"enable_id_white_list":true,"id_whitelist":["1234"]}}',
        encoding="utf-8",
    )

    result = verify_private_config_authority(
        config,
        expected_target_hash=expected_hash,
        expected_target_hash_algorithm="SHA-256",
        expected_target_normalization_version="NUMERIC_DECIMAL_V1",
    )
    captured = capsys.readouterr()

    assert result.config_status == "CONFIG_INVALID"
    assert result.authority_target_hash_matches_private_config is False
    assert result.reason.value == "AUTHORITY_TARGET_MISMATCH"
    assert target not in repr(result)
    assert expected_hash not in repr(result)
    assert captured.out == ""
    assert captured.err == ""


def test_authority_checker_fails_closed_when_normalization_boundary_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An internal normalization error maps to a fixed, non-sensitive reason."""

    config = tmp_path / "private.json"
    config.write_text(
        '{"platform_settings":{"enable_id_white_list":true,"id_whitelist":["1234"]}}',
        encoding="utf-8",
    )

    def raise_normalization_error(_: object) -> str:
        raise ValueError("secret-bearing failure")

    monkeypatch.setattr(
        safe_config_loader, "compute_private_target_hash", raise_normalization_error
    )
    result = verify_private_config_authority(
        config,
        expected_target_hash="0" * 64,
        expected_target_hash_algorithm="SHA-256",
        expected_target_normalization_version="NUMERIC_DECIMAL_V1",
    )

    assert result.config_status == "CONFIG_INVALID"
    assert result.authority_target_hash_matches_private_config is False
    assert result.reason.value == "TARGET_NORMALIZATION_FAILED"
    assert "secret-bearing failure" not in repr(result)


def test_authority_checker_permission_failure_is_redacted(tmp_path: Path) -> None:
    """Unsafe permissions are represented by an enum rather than an OS error."""

    config = tmp_path / "private.json"
    config.write_text("{}", encoding="utf-8")

    result = verify_private_config_authority(
        config,
        expected_target_hash="0" * 64,
        expected_target_hash_algorithm="SHA-256",
        expected_target_normalization_version="NUMERIC_DECIMAL_V1",
        permission_checker=lambda _: False,
    )

    assert result.config_status == "CONFIG_INVALID"
    assert result.reason.value == "CONFIG_PERMISSION_UNSAFE"
