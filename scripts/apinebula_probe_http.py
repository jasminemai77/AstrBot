"""Shared, redacted HTTP primitives for local ApiNebula probe scripts."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import httpx

CONNECT_TIMEOUT_SECONDS = 10.0
READ_TIMEOUT_SECONDS = 30.0
TIMEOUT = httpx.Timeout(
    connect=CONNECT_TIMEOUT_SECONDS,
    read=READ_TIMEOUT_SECONDS,
    write=READ_TIMEOUT_SECONDS,
    pool=CONNECT_TIMEOUT_SECONDS,
)
TRUST_ENV = True
VERIFY_TLS = True


class ConfigurationError(RuntimeError):
    """Raised when local provider configuration cannot be safely inspected."""


def load_config(path: Path) -> dict[str, Any]:
    """Read an existing JSON configuration without applying migrations.

    Args:
        path: Configuration object path.

    Returns:
        Decoded configuration mapping.

    Raises:
        ConfigurationError: If the configuration is not a JSON object.
    """

    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigurationError("configuration cannot be parsed safely") from exc
    if not isinstance(value, dict):
        raise ConfigurationError("configuration root is not an object")
    return value


def resolve_api_key(source: dict[str, Any]) -> str:
    """Resolve one configured provider key only for in-memory use.

    Args:
        source: Provider-source configuration mapping.

    Returns:
        Non-empty configured secret.

    Raises:
        ConfigurationError: If a safe single key is not configured.
    """

    raw_key = source.get("key") or source.get("api_key") or ""
    key = (
        str(raw_key[0]).strip()
        if isinstance(raw_key, list) and len(raw_key) == 1
        else str(raw_key).strip()
    )
    if not key:
        raise ConfigurationError("provider key is unavailable")
    return key


def build_headers(api_key: str) -> dict[str, str]:
    """Build an in-memory bearer header without logging it.

    Args:
        api_key: Provider secret kept in the local process.

    Returns:
        Authorization and JSON content headers.
    """

    return {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}


def create_http_client() -> httpx.Client:
    """Create the single HTTP client configuration shared by all probes.

    Returns:
        Synchronous HTTPX client with system environment parity enabled.
    """

    return httpx.Client(
        timeout=TIMEOUT,
        follow_redirects=False,
        trust_env=TRUST_ENV,
        verify=VERIFY_TLS,
    )


def proxy_environment_flags() -> dict[str, bool]:
    """Return proxy-presence flags without exposing proxy values.

    Returns:
        Presence booleans for standard proxy environment variables.
    """

    return {
        "proxy_env_http_set": bool(
            os.environ.get("HTTP_PROXY") or os.environ.get("http_proxy")
        ),
        "proxy_env_https_set": bool(
            os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
        ),
        "proxy_env_all_set": bool(
            os.environ.get("ALL_PROXY") or os.environ.get("all_proxy")
        ),
    }


def exception_diagnostics(exc: BaseException) -> tuple[str, str, str, str]:
    """Classify an exception without returning its message or sensitive data.

    Args:
        exc: Request exception to classify.

    Returns:
        Request stage, direct error type, root cause type, and OS error type.
    """

    current: BaseException | None = exc
    root: BaseException = exc
    os_error = "NONE"
    while current is not None:
        root = current
        if isinstance(current, OSError):
            os_error = type(current).__name__
        current = current.__cause__ or current.__context__
    if isinstance(exc, httpx.ConnectError):
        stage = "CONNECT"
    elif isinstance(exc, httpx.TimeoutException):
        stage = "CONNECT"
    elif isinstance(exc, httpx.ProtocolError):
        stage = "TLS"
    else:
        stage = "CONNECT"
    return stage, type(exc).__name__, type(root).__name__, os_error
