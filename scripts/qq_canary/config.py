"""Fail-closed environment configuration for the QQ canary harness."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit


class CanaryConfigurationError(ValueError):
    """Raised when local-only canary configuration is unsafe or incomplete."""


@dataclass(frozen=True)
class CanaryConfig:
    """Validated configuration sourced solely from environment variables."""

    peer_http_url: str
    peer_ws_url: str
    peer_token: str
    bot_qq: str
    test_qq: str
    stdout_log: Path
    stderr_log: Path
    send_timeout_seconds: int = 10
    inbound_timeout_seconds: int = 30
    reply_timeout_seconds: int = 90
    search_timeout_seconds: int = 150
    message_interval_seconds: int = 5

    @classmethod
    def from_environment(cls, environ: dict[str, str] | None = None) -> CanaryConfig:
        """Load and strictly validate configuration from environment variables.

        Args:
            environ: Optional test environment; defaults to ``os.environ``.

        Returns:
            Validated local-peer configuration.

        Raises:
            CanaryConfigurationError: If a required value is invalid or unsafe.
        """
        env = os.environ if environ is None else environ
        http_url = env.get("CANARY_PEER_HTTP_URL", "http://127.0.0.1:13000")
        ws_url = env.get("CANARY_PEER_WS_URL", "ws://127.0.0.1:13001")
        cls._validate_local_url(http_url, {"http", "https"}, "HTTP")
        cls._validate_local_url(ws_url, {"ws", "wss"}, "WebSocket")
        required = {
            "CANARY_BOT_QQ": env.get("CANARY_BOT_QQ", ""),
            "CANARY_TEST_QQ": env.get("CANARY_TEST_QQ", ""),
            "CANARY_ASTRBOT_STDOUT_LOG": env.get("CANARY_ASTRBOT_STDOUT_LOG", ""),
            "CANARY_ASTRBOT_STDERR_LOG": env.get("CANARY_ASTRBOT_STDERR_LOG", ""),
        }
        missing = [name for name, value in required.items() if not value.strip()]
        if missing:
            raise CanaryConfigurationError(
                f"missing required settings: {', '.join(missing)}"
            )
        token = env.get("CANARY_PEER_TOKEN", "")
        if not token and env.get("CANARY_ALLOW_EMPTY_LOCAL_TOKEN") != "1":
            raise CanaryConfigurationError("CANARY_PEER_TOKEN is required")
        bot_qq = required["CANARY_BOT_QQ"].strip()
        test_qq = required["CANARY_TEST_QQ"].strip()
        if bot_qq == test_qq:
            raise CanaryConfigurationError(
                "CANARY_BOT_QQ and CANARY_TEST_QQ must differ"
            )
        stdout_log = Path(required["CANARY_ASTRBOT_STDOUT_LOG"])
        stderr_log = Path(required["CANARY_ASTRBOT_STDERR_LOG"])
        for log_path in (stdout_log, stderr_log):
            if not log_path.is_file() or not os.access(log_path, os.R_OK):
                raise CanaryConfigurationError(f"log is unavailable: {log_path.name}")
        values: dict[str, int] = {}
        defaults = {
            "CANARY_SEND_TIMEOUT_SECONDS": 10,
            "CANARY_INBOUND_TIMEOUT_SECONDS": 30,
            "CANARY_REPLY_TIMEOUT_SECONDS": 90,
            "CANARY_SEARCH_TIMEOUT_SECONDS": 150,
            "CANARY_MESSAGE_INTERVAL_SECONDS": 5,
        }
        for name, default in defaults.items():
            try:
                values[name] = int(env.get(name, str(default)))
            except ValueError as exc:
                raise CanaryConfigurationError(f"{name} must be an integer") from exc
            if values[name] <= 0 or values[name] > 3600:
                raise CanaryConfigurationError(f"{name} must be between 1 and 3600")
        return cls(
            peer_http_url=http_url,
            peer_ws_url=ws_url,
            peer_token=token,
            bot_qq=bot_qq,
            test_qq=test_qq,
            stdout_log=stdout_log,
            stderr_log=stderr_log,
            send_timeout_seconds=values["CANARY_SEND_TIMEOUT_SECONDS"],
            inbound_timeout_seconds=values["CANARY_INBOUND_TIMEOUT_SECONDS"],
            reply_timeout_seconds=values["CANARY_REPLY_TIMEOUT_SECONDS"],
            search_timeout_seconds=values["CANARY_SEARCH_TIMEOUT_SECONDS"],
            message_interval_seconds=values["CANARY_MESSAGE_INTERVAL_SECONDS"],
        )

    @staticmethod
    def _validate_local_url(url: str, schemes: set[str], label: str) -> None:
        """Reject malformed and non-loopback peer URLs.

        Args:
            url: URL to validate.
            schemes: Allowed protocol schemes.
            label: Human-readable endpoint kind.

        Raises:
            CanaryConfigurationError: If the endpoint is not local-only.
        """
        parsed = urlsplit(url)
        if parsed.scheme not in schemes or parsed.hostname not in {
            "127.0.0.1",
            "localhost",
        }:
            raise CanaryConfigurationError(f"{label} URL must target localhost")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise CanaryConfigurationError(
                f"{label} URL must not contain credentials or query"
            )
