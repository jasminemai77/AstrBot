"""Tests for the non-echoing local configuration status command."""

import subprocess
import sys
from pathlib import Path


def _run_status(config_path: Path) -> subprocess.CompletedProcess[str]:
    """Run the status script against a test-only private config fixture.

    Args:
        config_path: Fixture path containing only fabricated values.

    Returns:
        The completed isolated Python command.
    """

    return subprocess.run(
        [
            sys.executable,
            "scripts/safe_config_status.py",
            "--config",
            str(config_path),
        ],
        check=False,
        capture_output=True,
        text=True,
    )


def test_status_command_never_echoes_nested_fake_secrets(tmp_path: Path) -> None:
    """Test that valid nested input only produces the fixed status schema."""

    fake_secret = "FAKE_PROVIDER_TOKEN_DO_NOT_USE"
    config = tmp_path / "private.json"
    config.write_text(
        "{"
        '"platform_settings":{"enable_id_white_list":true,"id_whitelist":["1234"]},'
        f'"nested":{{"authorization":"{fake_secret}","url":"https://invalid/?token={fake_secret}"}}'
        "}",
        encoding="utf-8",
    )

    result = _run_status(config)

    assert result.returncode == 0
    assert result.stderr == ""
    assert fake_secret not in result.stdout
    assert result.stdout.splitlines() == [
        "config_status=CONFIG_VALID",
        "whitelist_enabled=true",
        "whitelist_entry_count=1",
        "whitelist_shape_valid=true",
        "sensitive_plaintext_emitted=false",
    ]


def test_status_command_redacts_malformed_fake_secret(tmp_path: Path) -> None:
    """Test that parser errors cannot echo a fake credential or input fragment."""

    fake_secret = "FAKE_JWT_DO_NOT_USE"
    config = tmp_path / "private.json"
    config.write_text(f'{{"cookie":"{fake_secret}"', encoding="utf-8")

    result = _run_status(config)

    assert result.returncode == 1
    assert result.stderr == ""
    assert fake_secret not in result.stdout
    assert result.stdout.splitlines() == [
        "config_status=CONFIG_PARSE_FAILED",
        "whitelist_enabled=UNKNOWN",
        "whitelist_entry_count=UNKNOWN",
        "whitelist_shape_valid=false",
        "sensitive_plaintext_emitted=false",
    ]
