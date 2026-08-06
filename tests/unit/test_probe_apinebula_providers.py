"""Tests for the redacted local ApiNebula model-directory probe."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "probe_apinebula_providers", ROOT / "scripts/probe_apinebula_providers.py"
)
assert SPEC and SPEC.loader
PROBE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PROBE)


def _config() -> dict:
    """Return an in-memory configuration containing both required sources."""

    return {
        "provider_sources": [
            {
                "id": source_id,
                "enable": True,
                "api_base": "https://apinebula.ai/v1",
                "key": "test-only-secret",
            }
            for source_id in PROBE._PROVIDERS
        ],
        "provider": [
            {
                "provider_source_id": source_id,
                "enable": True,
                "model": model,
            }
            for source_id, model in PROBE._PROVIDERS.items()
        ],
    }


def test_models_url_does_not_duplicate_v1() -> None:
    """A configured OpenAI root ending in v1 gets exactly one models suffix."""

    assert (
        PROBE._normalized_models_url("https://apinebula.ai/v1")
        == "https://apinebula.ai/v1/models"
    )


def test_probe_output_keeps_keys_and_response_bodies_out_of_memory_result(
    monkeypatch,
) -> None:
    """Return only the required summary fields from a successful directory read."""

    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["authorization"] = request.headers.get("authorization")
        return httpx.Response(
            200,
            json={"data": [{"id": "gemini-3.5-flash"}, {"id": "other"}]},
        )

    original_client = PROBE.httpx.Client
    monkeypatch.setattr(
        PROBE.httpx,
        "Client",
        lambda **kwargs: original_client(
            transport=httpx.MockTransport(handler), **kwargs
        ),
    )

    result, success = PROBE._probe_one(_config(), "apinebula_gemini")

    assert success is True
    assert captured["url"] == "https://apinebula.ai/v1/models"
    assert captured["authorization"] == "Bearer test-only-secret"
    assert result == {
        "provider_id": "apinebula_gemini",
        "request_sent": True,
        "http_status": 200,
        "tls_ok": True,
        "response_json_valid": True,
        "model_count": 2,
        "configured_model": "gemini-3.5-flash",
        "configured_model_present": True,
        "error_class": "NONE",
    }
