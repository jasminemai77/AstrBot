"""Tests for fail-closed QQ canary environment configuration."""

from pathlib import Path

import pytest

from scripts.qq_canary.config import CanaryConfig, CanaryConfigurationError


def test_config_accepts_loopback_and_readable_logs(tmp_path: Path) -> None:
    """Local endpoints and separate QQ accounts form a valid configuration."""
    stdout = tmp_path / "stdout.log"
    stderr = tmp_path / "stderr.log"
    stdout.touch()
    stderr.touch()
    config = CanaryConfig.from_environment(
        {
            "CANARY_PEER_TOKEN": "local-token",
            "CANARY_BOT_QQ": "10001",
            "CANARY_TEST_QQ": "10002",
            "CANARY_ASTRBOT_STDOUT_LOG": str(stdout),
            "CANARY_ASTRBOT_STDERR_LOG": str(stderr),
        }
    )
    assert config.peer_http_url == "http://127.0.0.1:13000"


@pytest.mark.parametrize("url", ["http://0.0.0.0:13000", "http://example.com"])
def test_config_rejects_non_loopback_http(url: str, tmp_path: Path) -> None:
    """Remote or all-interface endpoints are rejected."""
    stdout = tmp_path / "stdout.log"
    stderr = tmp_path / "stderr.log"
    stdout.touch()
    stderr.touch()
    env = {
        "CANARY_PEER_HTTP_URL": url,
        "CANARY_PEER_TOKEN": "local-token",
        "CANARY_BOT_QQ": "10001",
        "CANARY_TEST_QQ": "10002",
        "CANARY_ASTRBOT_STDOUT_LOG": str(stdout),
        "CANARY_ASTRBOT_STDERR_LOG": str(stderr),
    }
    with pytest.raises(CanaryConfigurationError, match="localhost"):
        CanaryConfig.from_environment(env)


def test_config_rejects_equal_accounts_and_missing_log(tmp_path: Path) -> None:
    """Equal accounts and unavailable logs fail before external calls."""
    stdout = tmp_path / "stdout.log"
    stdout.touch()
    env = {
        "CANARY_PEER_TOKEN": "local-token",
        "CANARY_BOT_QQ": "10001",
        "CANARY_TEST_QQ": "10001",
        "CANARY_ASTRBOT_STDOUT_LOG": str(stdout),
        "CANARY_ASTRBOT_STDERR_LOG": str(tmp_path / "missing.log"),
    }
    with pytest.raises(CanaryConfigurationError, match="must differ"):
        CanaryConfig.from_environment(env)
