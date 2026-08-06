"""Run a redacted, read-only local model-directory probe for ApiNebula.

The probe intentionally uses AstrBot's configured data path but reads the JSON
directly so it cannot trigger configuration migration or persistence. It never
calls a generation endpoint and does not retain response bodies on disk.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx
from apinebula_probe_http import (
    ConfigurationError,
    create_http_client,
    load_config,
    resolve_api_key,
)

from astrbot.core.utils.astrbot_path import get_astrbot_data_path

_PROVIDERS = {
    "apinebula_gemini": "gemini-3.5-flash",
    "apinebula_gemini-image": "gemini-3.5-flash",
}
_CONFIG_PATH = Path(get_astrbot_data_path()) / "cmd_config.json"


def _normalized_models_url(base_url: object) -> str:
    """Normalize an OpenAI-compatible base URL to one models endpoint.

    Args:
        base_url: Configured provider API base URL.

    Returns:
        A HTTPS ``/models`` endpoint with exactly one optional ``/v1`` path.

    Raises:
        ConfigurationError: If the base URL is not a safe absolute HTTPS URL.
    """

    raw = str(base_url or "").strip().rstrip("/")
    parsed = urlsplit(raw)
    if (
        parsed.scheme != "https"
        or not parsed.netloc
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ConfigurationError("provider base URL is unsafe")
    path = parsed.path.rstrip("/")
    if path.endswith("/v1"):
        normalized_path = f"{path}/models"
    elif path:
        normalized_path = f"{path}/v1/models"
    else:
        normalized_path = "/v1/models"
    return urlunsplit((parsed.scheme, parsed.netloc, normalized_path, "", ""))


def _configured_model(
    providers: Iterable[object], source_id: str, expected_model: str
) -> str:
    """Read the enabled provider model for one configured source.

    Args:
        providers: Root ``provider`` configuration values.
        source_id: Provider-source identifier.
        expected_model: Canary model that must be explicitly enabled.

    Returns:
        The safe model identifier.

    Raises:
        ConfigurationError: If the required enabled model is not configured.
    """

    matches = [
        entry
        for entry in providers
        if isinstance(entry, dict)
        and entry.get("provider_source_id") == source_id
        and entry.get("enable") is True
        and str(entry.get("model") or "") == expected_model
    ]
    if len(matches) != 1:
        raise ConfigurationError("configured canary model is missing or ambiguous")
    return str(matches[0]["model"])


def _provider_settings(config: dict[str, Any], source_id: str) -> tuple[str, str, str]:
    """Extract one provider's endpoint, in-memory key, and selected model.

    Args:
        config: Existing AstrBot root configuration.
        source_id: Source identifier to inspect.

    Returns:
        Provider ID, normalized models URL, and safe configured model ID.

    Raises:
        ConfigurationError: If the source or required fields are unavailable.
    """

    sources = config.get("provider_sources")
    providers = config.get("provider")
    if not isinstance(sources, list) or not isinstance(providers, list):
        raise ConfigurationError("provider configuration is malformed")
    source_matches = [
        entry
        for entry in sources
        if isinstance(entry, dict)
        and entry.get("id") == source_id
        and entry.get("enable") is True
    ]
    if len(source_matches) != 1:
        raise ConfigurationError("provider source is missing or ambiguous")
    source = source_matches[0]
    api_key = resolve_api_key(source)
    models_url = _normalized_models_url(source.get("api_base"))
    model = _configured_model(providers, source_id, _PROVIDERS[source_id])
    return models_url, api_key, model


def _probe_one(config: dict[str, Any], provider_id: str) -> tuple[dict[str, Any], bool]:
    """Read one provider's OpenAI-compatible models directory.

    Args:
        config: Parsed AstrBot configuration.
        provider_id: Provider source to inspect.

    Returns:
        A redacted result row and whether the directory read succeeded.
    """

    result: dict[str, Any] = {
        "provider_id": provider_id,
        "request_sent": False,
        "http_status": "NONE",
        "tls_ok": False,
        "response_json_valid": False,
        "model_count": 0,
        "configured_model": "NONE",
        "configured_model_present": False,
        "error_class": "NONE",
    }
    headers: dict[str, str] = {}
    response: httpx.Response | None = None
    payload: Any = None
    api_key = ""
    models_url = ""
    try:
        models_url, api_key, configured_model = _provider_settings(config, provider_id)
        result["configured_model"] = configured_model
        headers["Authorization"] = f"Bearer {api_key}"
        with create_http_client() as client:
            result["request_sent"] = True
            response = client.get(models_url, headers=headers)
        result["http_status"] = response.status_code
        result["tls_ok"] = True
        if response.status_code != 200:
            return result, False
        try:
            payload = response.json()
        except (json.JSONDecodeError, ValueError):
            result["error_class"] = "JSONDecodeError"
            return result, False
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            result["error_class"] = "ResponseSchemaError"
            return result, False
        model_ids = {
            str(item.get("id"))
            for item in payload["data"]
            if isinstance(item, dict) and isinstance(item.get("id"), str)
        }
        result["response_json_valid"] = True
        result["model_count"] = len(model_ids)
        result["configured_model_present"] = configured_model in model_ids
        return result, bool(result["configured_model_present"])
    except ConfigurationError:
        result["error_class"] = "ConfigurationError"
        return result, False
    except httpx.HTTPError as exc:
        result["error_class"] = type(exc).__name__
        return result, False
    except Exception as exc:  # noqa: BLE001
        result["error_class"] = type(exc).__name__
        return result, False
    finally:
        headers.clear()
        api_key = ""
        models_url = ""
        del response
        del payload


def main() -> int:
    """Execute both redacted probes and return the specified status code.

    Returns:
        Zero when both directories are readable, two for a probe failure, or
        three when AstrBot's configuration cannot be parsed safely.
    """

    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        config = load_config(_CONFIG_PATH)
        # Validate both source entries before opening a network connection. This
        # distinguishes an unsafe local configuration (exit 3) from a remote
        # directory request that failed (exit 2).
        for provider_id in _PROVIDERS:
            settings = _provider_settings(config, provider_id)
            del settings
    except ConfigurationError:
        print("APINEBULA_PROVIDER_PROBE")
        for provider_id in _PROVIDERS:
            print(f"provider_id={provider_id}")
            print("request_sent=false")
            print("http_status=NONE")
            print("tls_ok=false")
            print("response_json_valid=false")
            print("model_count=0")
            print("configured_model=NONE")
            print("configured_model_present=false")
            print("error_class=ConfigurationError")
        return 3

    print("APINEBULA_PROVIDER_PROBE")
    outcomes = []
    for provider_id in _PROVIDERS:
        result, success = _probe_one(config, provider_id)
        outcomes.append(success)
        for key in (
            "provider_id",
            "request_sent",
            "http_status",
            "tls_ok",
            "response_json_valid",
            "model_count",
            "configured_model",
            "configured_model_present",
            "error_class",
        ):
            value = result[key]
            print(f"{key}={str(value).lower() if isinstance(value, bool) else value}")
    return 0 if all(outcomes) else 2


if __name__ == "__main__":
    raise SystemExit(main())
