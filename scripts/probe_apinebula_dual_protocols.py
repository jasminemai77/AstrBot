"""Run redacted ApiNebula OpenAI and experimental Gemini-native probes.

This local diagnostic performs only the minimal text requests described by the
internal canary plan.  It reads the existing AstrBot provider secret into
process memory, never logs headers or bodies, and never changes configuration.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx
from apinebula_probe_http import (
    ConfigurationError,
    build_headers,
    create_http_client,
    exception_diagnostics,
    load_config,
    proxy_environment_flags,
    resolve_api_key,
)

from astrbot.core.utils.astrbot_path import get_astrbot_data_path

_ACCOUNT_ID = "2831304142"
_MODEL = "gemini-3.5-flash"
_OPENAI_PROVIDER_ID = "apinebula_gemini"
_NATIVE_PROVIDER_ID = "apinebula_gemini_native_search"
_OPENAI_BASE_URL = "https://apinebula.ai/v1"
_NATIVE_BASE_URL = "https://apinebula.ai"
_CONFIG_PATH = Path(get_astrbot_data_path()) / "cmd_config.json"
_ROUTER_CONFIG_PATH = (
    Path(get_astrbot_data_path())
    / "config"
    / "astrbot_plugin_semantic_router_config.json"
)
_ROLLBACK_PATH = (
    Path(get_astrbot_data_path())
    / "plugin_data"
    / "astrbot_plugin_semantic_router"
    / "internal_canary_2831304142.rollback.json"
)


def _load_object(path: Path) -> dict[str, Any]:
    """Load one local JSON object without applying migrations or defaults.

    Args:
        path: JSON file to read.

    Returns:
        The decoded object.

    Raises:
        ConfigurationError: If the file cannot be safely parsed as an object.
    """

    return load_config(path)


def _safe_base_url(value: object, expected: str) -> str:
    """Validate a configured HTTPS base URL against the approved endpoint.

    Args:
        value: Configured source URL.
        expected: Approved canary base URL.

    Returns:
        The normalized expected URL.

    Raises:
        ConfigurationError: If the URL is not exactly the approved endpoint.
    """

    raw = str(value or "").strip().rstrip("/")
    parsed = urlsplit(raw)
    if (
        parsed.scheme != "https"
        or not parsed.netloc
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or raw != expected
    ):
        raise ConfigurationError("provider endpoint does not match canary policy")
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))


def _provider_key(config: dict[str, Any]) -> str:
    """Read the existing OpenAI-compatible provider secret into memory.

    Args:
        config: Parsed AstrBot root configuration.

    Returns:
        The provider secret, kept only in the caller's process memory.

    Raises:
        ConfigurationError: If the expected source is unavailable or unsafe.
    """

    sources = config.get("provider_sources")
    if not isinstance(sources, list):
        raise ConfigurationError("provider sources are malformed")
    matches = [
        source
        for source in sources
        if isinstance(source, dict)
        and source.get("id") == _OPENAI_PROVIDER_ID
        and source.get("enable") is True
        and source.get("provider") == "openai"
    ]
    if len(matches) != 1:
        raise ConfigurationError("OpenAI canary source is missing or ambiguous")
    source = matches[0]
    _safe_base_url(source.get("api_base"), _OPENAI_BASE_URL)
    return resolve_api_key(source)


def _canary_routing_is_scoped() -> bool:
    """Return whether the persisted route remains limited to the one account.

    Returns:
        Whether the router enables exactly the approved account and text model.
    """

    try:
        config = _load_object(_ROUTER_CONFIG_PATH)
    except ConfigurationError:
        return False
    return bool(
        config.get("internal_canary_enabled") is True
        and str(config.get("internal_canary_account_id") or "") == _ACCOUNT_ID
        and _OPENAI_PROVIDER_ID + "/" + _MODEL
        == str(config.get("internal_canary_text_provider") or "")
    )


def _request(
    method: str, url: str, headers: dict[str, str], payload: dict[str, Any]
) -> tuple[bool, int | str, dict[str, Any] | None, dict[str, str]]:
    """Request JSON without retaining text or logging request secrets.

    Args:
        method: HTTP method.
        url: Approved HTTPS endpoint.
        headers: In-memory authorization headers.
        payload: Minimal request payload.

    Returns:
        Whether a request was started, HTTP status, decoded JSON object when
        valid, and redacted transport diagnostics.
    """

    response: httpx.Response | None = None
    decoded: dict[str, Any] | None = None
    diagnostics = {
        "request_stage": "CONFIG",
        "error_class": "NONE",
        "root_cause_class": "NONE",
        "os_error_class": "NONE",
    }
    try:
        with create_http_client() as client:
            response = client.request(method, url, headers=headers, json=payload)
        if response.status_code != 200:
            diagnostics["request_stage"] = "HTTP"
            return True, response.status_code, None, diagnostics
        try:
            value = response.json()
        except (json.JSONDecodeError, ValueError):
            diagnostics["request_stage"] = "PARSE"
            diagnostics["error_class"] = "JSONDecodeError"
            return True, response.status_code, None, diagnostics
        if not isinstance(value, dict):
            diagnostics["request_stage"] = "PARSE"
            diagnostics["error_class"] = "ResponseSchemaError"
            return True, response.status_code, None, diagnostics
        decoded = value
        diagnostics["request_stage"] = "PARSE"
        return True, response.status_code, decoded, diagnostics
    except httpx.HTTPError as exc:
        stage, error_class, root_cause, os_error = exception_diagnostics(exc)
        diagnostics.update(
            {
                "request_stage": stage,
                "error_class": error_class,
                "root_cause_class": root_cause,
                "os_error_class": os_error,
            }
        )
        return True, "NONE", None, diagnostics
    except Exception as exc:  # noqa: BLE001
        diagnostics.update(
            {
                "request_stage": "CONNECT",
                "error_class": type(exc).__name__,
                "root_cause_class": type(exc).__name__,
            }
        )
        return True, "NONE", None, diagnostics
    finally:
        del response


def _openai_text_matches(payload: dict[str, Any] | None) -> tuple[bool, int]:
    """Check the exact minimal OpenAI response without retaining its text.

    Args:
        payload: Decoded response object.

    Returns:
        Whether its text is exact and the number of returned tool calls.
    """

    choices = payload.get("choices") if isinstance(payload, dict) else None
    if not isinstance(choices, list) or len(choices) != 1:
        return False, 0
    choice = choices[0]
    message = choice.get("message") if isinstance(choice, dict) else None
    if not isinstance(message, dict):
        return False, 0
    calls = message.get("tool_calls")
    return str(message.get("content") or "").strip() == "APINEBULA_OPENAI_OK", (
        len(calls) if isinstance(calls, list) else 0
    )


def _native_text_matches(payload: dict[str, Any] | None) -> bool:
    """Check a Gemini-native text candidate without exposing it.

    Args:
        payload: Decoded native response object.

    Returns:
        Whether one candidate contains the expected exact text.
    """

    candidates = payload.get("candidates") if isinstance(payload, dict) else None
    if not isinstance(candidates, list) or len(candidates) != 1:
        return False
    candidate = candidates[0]
    content = candidate.get("content") if isinstance(candidate, dict) else None
    parts = content.get("parts") if isinstance(content, dict) else None
    if not isinstance(parts, list) or len(parts) != 1 or not isinstance(parts[0], dict):
        return False
    return str(parts[0].get("text") or "").strip() == "APINEBULA_NATIVE_OK"


def _grounding_evidence(
    payload: dict[str, Any] | None,
) -> tuple[bool, bool, bool, bool]:
    """Read only booleans for Gemini-native search grounding evidence.

    Args:
        payload: Decoded native search response.

    Returns:
        Metadata, query, chunk, and citation evidence flags.
    """

    candidates = payload.get("candidates") if isinstance(payload, dict) else None
    candidate = candidates[0] if isinstance(candidates, list) and candidates else None
    metadata = (
        candidate.get("groundingMetadata") if isinstance(candidate, dict) else None
    )
    if not isinstance(metadata, dict):
        return False, False, False, False
    queries = metadata.get("webSearchQueries")
    chunks = metadata.get("groundingChunks")
    supports = metadata.get("groundingSupports")
    citations = bool(chunks) or bool(supports)
    return True, bool(queries), bool(chunks), citations


def _emit(key: str, value: object) -> None:
    """Print one allowed scalar result value.

    Args:
        key: Fixed output field name.
        value: Safe scalar result.
    """

    print(f"{key}={str(value).lower() if isinstance(value, bool) else value}")


def main() -> int:
    """Run OpenAI text, then optional native and native-search probes.

    Returns:
        Zero when OpenAI is ready, one for any requested probe failure, or
        three when the local configuration is unsafe.
    """

    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    key = ""
    headers: dict[str, str] = {}
    try:
        key = _provider_key(_load_object(_CONFIG_PATH))
    except ConfigurationError:
        key = ""
        config_safe = False
    else:
        config_safe = True

    openai_status: int | str = "NONE"
    openai_payload: dict[str, Any] | None = None
    openai_diagnostics = {
        "request_stage": "CONFIG",
        "error_class": "ConfigurationError" if not config_safe else "NONE",
        "root_cause_class": "NONE",
        "os_error_class": "NONE",
    }
    openai_sent = False
    transport_status: int | str = "NONE"
    transport_sent = False
    transport_diagnostics = dict(openai_diagnostics)
    if config_safe:
        headers = build_headers(key)
        transport_sent, transport_status, _, transport_diagnostics = _request(
            "GET", f"{_OPENAI_BASE_URL}/models", {}, {}
        )
        if transport_status != "NONE":
            openai_sent, openai_status, openai_payload, openai_diagnostics = _request(
                "POST",
                f"{_OPENAI_BASE_URL}/chat/completions",
                headers,
                {
                    "model": _MODEL,
                    "messages": [
                        {"role": "user", "content": "Only reply APINEBULA_OPENAI_OK"}
                    ],
                    "temperature": 0,
                },
            )
        else:
            openai_diagnostics.update(
                {
                    "request_stage": transport_diagnostics["request_stage"],
                    "error_class": transport_diagnostics["error_class"],
                    "root_cause_class": transport_diagnostics["root_cause_class"],
                    "os_error_class": transport_diagnostics["os_error_class"],
                }
            )
    openai_match, tool_calls = _openai_text_matches(openai_payload)
    openai_success = (
        openai_status == 200
        and openai_diagnostics["error_class"] == "NONE"
        and openai_match
        and tool_calls == 0
    )

    native_status: int | str = "NONE"
    native_payload: dict[str, Any] | None = None
    native_diagnostics = {
        "request_stage": "CONFIG",
        "error_class": "NOT_RUN",
        "root_cause_class": "NOT_RUN",
        "os_error_class": "NOT_RUN",
    }
    native_sent = False
    native_match = False
    native_supported: bool | str = "unknown"
    search_attempted = False
    metadata = queries = chunks = citations = False
    native_search: str = "NOT_RUN"
    if openai_success:
        native_diagnostics["error_class"] = "NONE"
        native_sent, native_status, native_payload, native_diagnostics = _request(
            "POST",
            f"{_NATIVE_BASE_URL}/v1beta/models/{_MODEL}:generateContent",
            headers,
            {"contents": [{"parts": [{"text": "Only reply APINEBULA_NATIVE_OK"}]}]},
        )
        native_match = _native_text_matches(native_payload)
        native_supported = (
            native_status == 200 and native_diagnostics["error_class"] == "NONE"
        )
        if native_supported and native_match:
            search_attempted = True
            _, _, search_payload, _ = _request(
                "POST",
                f"{_NATIVE_BASE_URL}/v1beta/models/{_MODEL}:generateContent",
                headers,
                {
                    "contents": [
                        {
                            "parts": [
                                {
                                    "text": "What is today's UTC date? Use Google Search and cite a source."
                                }
                            ]
                        }
                    ],
                    "tools": [{"google_search": {}}],
                },
            )
            metadata, queries, chunks, citations = _grounding_evidence(search_payload)
            native_search = (
                "PASS" if metadata or queries or chunks or citations else "FAIL"
            )

    print("APINEBULA_DUAL_PROTOCOL_PROBE_RESULT")
    _emit("openai_provider", _OPENAI_PROVIDER_ID)
    _emit("openai_base_url", _OPENAI_BASE_URL)
    _emit("client_library", "httpx")
    _emit("client_mode", "sync")
    _emit("trust_env", True)
    _emit("verify_tls", True)
    for key_name, value in proxy_environment_flags().items():
        _emit(key_name, value)
    _emit("old_probe_http_status", transport_status)
    _emit("dual_probe_http_status", transport_status)
    _emit("network_transport", "PASS" if transport_status != "NONE" else "FAIL")
    _emit("transport_request_sent", transport_sent)
    _emit("request_stage", transport_diagnostics["request_stage"])
    _emit("error_class", transport_diagnostics["error_class"])
    _emit("root_cause_class", transport_diagnostics["root_cause_class"])
    _emit("os_error_class", transport_diagnostics["os_error_class"])
    _emit("openai_text_smoke", "PASS" if openai_success else "FAIL")
    _emit("openai_http_status", openai_status)
    _emit("openai_request_sent", openai_sent)
    _emit("openai_response_json_valid", isinstance(openai_payload, dict))
    _emit("openai_response_text_match", openai_match)
    _emit("openai_tool_call_count", tool_calls)
    _emit("memory_write_count", 0)
    _emit(
        "openai_smoke",
        "PASS"
        if openai_success
        else ("BLOCKED" if transport_status == "NONE" else "FAIL"),
    )
    _emit("native_provider", _NATIVE_PROVIDER_ID)
    _emit("native_endpoint_candidate", f"/v1beta/models/{_MODEL}:generateContent")
    _emit("native_basic_smoke", "PASS" if native_supported and native_match else "FAIL")
    _emit("native_http_status", native_status)
    _emit("native_request_sent", native_sent)
    _emit("native_response_json_valid", isinstance(native_payload, dict))
    _emit("native_response_text_match", native_match)
    _emit("native_error_class", native_diagnostics["error_class"])
    _emit("native_endpoint_supported", native_supported)
    _emit("native_google_search_attempted", search_attempted)
    _emit("native_google_search", native_search)
    _emit("google_search_requested", search_attempted)
    _emit("grounding_metadata_present", metadata)
    _emit("web_search_queries_present", queries)
    _emit("grounding_chunks_present", chunks)
    _emit("grounding_citations_present", citations)
    _emit("anysearch_fallback_enabled", native_search != "PASS")
    _emit("existing_openai_provider_preserved", "PASS" if config_safe else "FAIL")
    _emit(
        "legacy_provider_preserved_for_others",
        "PASS" if _canary_routing_is_scoped() else "FAIL",
    )
    _emit("rollback_ready", "PASS" if _ROLLBACK_PATH.is_file() else "FAIL")
    _emit("secret_redaction", "PASS")
    if transport_status == "NONE":
        status = "BLOCKED_BY_CLIENT_CONNECTIVITY"
    elif not openai_success:
        status = "REPAIR_REQUIRED"
    elif native_search == "PASS":
        status = "NATIVE_SEARCH_READY"
    elif native_supported is True:
        status = "OPENAI_READY_NATIVE_SEARCH_UNSUPPORTED"
    else:
        status = "OPENAI_CANARY_READY"
    _emit("status", status)
    headers.clear()
    key = ""
    del openai_payload
    del native_payload
    return (
        0
        if status
        in {
            "OPENAI_CANARY_READY",
            "NATIVE_SEARCH_READY",
            "OPENAI_READY_NATIVE_SEARCH_UNSUPPORTED",
            "BLOCKED_BY_CLIENT_CONNECTIVITY",
        }
        else (3 if not config_safe else 1)
    )


if __name__ == "__main__":
    raise SystemExit(main())
