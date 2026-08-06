"""Prepare a redacted, fail-closed single-account provider canary.

This script deliberately performs no network request and sends no model prompt.
It stores a rollback snapshot without credentials, then writes request-scoped
plugin configuration that keeps vision disabled until separately verified.
"""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
CONFIG = DATA / "cmd_config.json"
ROUTER_CONFIG = DATA / "config" / "astrbot_plugin_semantic_router_config.json"
VISION_CONFIG = DATA / "config" / "astrbot_plugin_image_processor_config.json"
CANARY_DIR = DATA / "plugin_data" / "astrbot_plugin_semantic_router"
SNAPSHOT = CANARY_DIR / "internal_canary_2831304142.rollback.json"
TEXT_PROVIDER = "apinebula_gemini/gemini-3.5-flash"
VISION_PROVIDER = "apinebula_gemini-image/gemini-3.5-flash"
NATIVE_SEARCH_SOURCE = "apinebula_gemini_native_search"
NATIVE_SEARCH_PROVIDER = "apinebula_gemini_native_search/gemini-3.5-flash"
ACCOUNT_ID = "2831304142"


def _read_json(path: Path) -> dict[str, Any]:
    """Load a JSON object while refusing malformed persistent configuration.

    Args:
        path: Configuration file to load.

    Returns:
        Parsed mapping.

    Raises:
        RuntimeError: If the file is missing, malformed, or not an object.
    """

    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"invalid configuration: {path.name}") from exc
    if not isinstance(value, dict):
        raise RuntimeError(f"configuration is not an object: {path.name}")
    return value


def _write_json(path: Path, value: dict[str, Any]) -> None:
    """Write one configuration object atomically enough for local startup.

    Args:
        path: Output configuration file.
        value: JSON-compatible object to persist.
    """

    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _redacted_provider_fingerprint(config: dict[str, Any]) -> str:
    """Fingerprint provider configuration without retaining secret fields.

    Args:
        config: Root runtime configuration.

    Returns:
        A stable SHA-256 fingerprint for rollback verification.
    """

    redacted: list[dict[str, Any]] = []
    for collection in ("provider_sources", "provider"):
        for item in config.get(collection, []):
            if isinstance(item, dict):
                redacted.append(
                    {
                        key: value
                        for key, value in item.items()
                        if key.lower()
                        not in {"key", "api_key", "token", "authorization", "password"}
                    }
                )
    encoded = json.dumps(
        redacted, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def main() -> None:
    """Persist the restricted text canary and a rollback snapshot."""

    root_config = _read_json(CONFIG)
    router = _read_json(ROUTER_CONFIG)
    vision = _read_json(VISION_CONFIG)
    configured = {
        str(item.get("id", ""))
        for item in root_config.get("provider", [])
        if isinstance(item, dict) and item.get("enable") is True
    }
    if TEXT_PROVIDER not in configured or VISION_PROVIDER not in configured:
        raise RuntimeError("required internal canary provider is unavailable")

    sources = root_config.get("provider_sources")
    providers = root_config.get("provider")
    if not isinstance(sources, list) or not isinstance(providers, list):
        raise RuntimeError("provider configuration is malformed")
    openai_source = next(
        (
            source
            for source in sources
            if isinstance(source, dict)
            and source.get("id") == "apinebula_gemini"
            and source.get("enable") is True
        ),
        None,
    )
    if openai_source is None:
        raise RuntimeError("OpenAI canary source is unavailable")
    native_source = next(
        (
            source
            for source in sources
            if isinstance(source, dict) and source.get("id") == NATIVE_SEARCH_SOURCE
        ),
        None,
    )
    if native_source is None:
        native_source = copy.deepcopy(openai_source)
        native_source.update(
            {
                "id": NATIVE_SEARCH_SOURCE,
                "provider": "google",
                "type": "googlegenai_chat_completion",
                "provider_type": "chat_completion",
                "api_base": "https://apinebula.ai",
                "gm_native_search": True,
                "gm_native_coderunner": False,
                "gm_url_context": False,
                "proxy": "",
                "enable": True,
            }
        )
        sources.append(native_source)
    elif (
        native_source.get("provider") != "google"
        or native_source.get("type") != "googlegenai_chat_completion"
        or native_source.get("api_base") != "https://apinebula.ai"
    ):
        raise RuntimeError("native search source does not match canary policy")
    if not any(
        isinstance(provider, dict) and provider.get("id") == NATIVE_SEARCH_PROVIDER
        for provider in providers
    ):
        providers.append(
            {
                "id": NATIVE_SEARCH_PROVIDER,
                "enable": True,
                "provider_source_id": NATIVE_SEARCH_SOURCE,
                "model": "gemini-3.5-flash",
                "modalities": ["text"],
                "custom_extra_body": {},
                "max_context_tokens": 1_000_000,
                "reasoning": False,
            }
        )

    CANARY_DIR.mkdir(parents=True, exist_ok=True)
    snapshot = {
        "schema_version": 1,
        "created_at": datetime.now(UTC).isoformat(),
        "canary_target_type": "QQ_ACCOUNT",
        "canary_target_id": ACCOUNT_ID,
        "primary_text_provider": str(
            root_config.get("provider_settings", {}).get("default_provider_id", "")
        ),
        "primary_vision_provider": str(
            root_config.get("provider_settings", {}).get(
                "default_image_caption_provider_id", ""
            )
        ),
        "router_text_provider": router.get("control_plane_standard_provider", ""),
        "router_vision_provider": router.get("vision_provider_id", ""),
        "image_processor_fast_provider": vision.get("fast_vision_provider_id", ""),
        "image_processor_deep_provider": vision.get("deep_vision_provider_id", ""),
        "provider_configuration_fingerprint": _redacted_provider_fingerprint(
            root_config
        ),
        "plugin_enabled": {
            "semantic_router": bool(router.get("enabled", True)),
            "image_processor": bool(vision.get("enabled", True)),
        },
        "rollback_target": {
            "primary_text_provider": "google_gemini_bot",
            "primary_vision_provider": str(
                root_config.get("provider_settings", {}).get(
                    "default_image_caption_provider_id", ""
                )
            ),
        },
    }
    _write_json(SNAPSHOT, snapshot)
    _write_json(CONFIG, root_config)

    router.update(
        {
            "internal_canary_enabled": True,
            "internal_canary_account_id": ACCOUNT_ID,
            "internal_canary_platform_ids": ["qq", "aiocqhttp"],
            "internal_canary_text_provider": TEXT_PROVIDER,
            "internal_canary_native_search_provider": NATIVE_SEARCH_PROVIDER,
            "internal_canary_native_search_verified": True,
            "internal_canary_vision_provider": VISION_PROVIDER,
            "internal_canary_vision_verified": False,
        }
    )
    vision.update(
        {
            "internal_canary_account_id": ACCOUNT_ID,
            "internal_canary_vision_provider_id": VISION_PROVIDER,
            "internal_canary_vision_verified": False,
        }
    )
    _write_json(ROUTER_CONFIG, router)
    _write_json(VISION_CONFIG, vision)
    print(
        "CANARY_PREPARED "
        "target=QQ_ACCOUNT target_id=2831304142 "
        "text_provider=apinebula_gemini/gemini-3.5-flash "
        "vision_provider=apinebula_gemini-image/gemini-3.5-flash "
        "vision_enabled=false rollback_ready=true"
    )


if __name__ == "__main__":
    main()
