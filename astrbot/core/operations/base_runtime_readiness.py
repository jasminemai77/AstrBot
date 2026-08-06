"""Separate persistent configuration from initialized runtime readiness."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from astrbot.core.config.astrbot_config import AstrBotConfig


class PersistentConfigurationStatus(StrEnum):
    """Fail-closed classifications for persisted platform configuration."""

    READY = "PERSISTENT_CONFIGURATION_READY"
    PLATFORM_CONFIGURATION_MISSING = "PLATFORM_CONFIGURATION_MISSING"
    PLATFORM_DISABLED = "PLATFORM_DISABLED"
    CONFIGURATION_INVALID = "PERSISTENT_CONFIGURATION_INVALID"


class RuntimePlatformStatus(StrEnum):
    """Classifications for platform objects that only exist after startup."""

    RUNTIME_NOT_STARTED = "RUNTIME_NOT_STARTED"
    RUNTIME_PLATFORM_INSTANCE_NOT_CREATED = "RUNTIME_PLATFORM_INSTANCE_NOT_CREATED"
    LISTENER_NOT_READY = "LISTENER_NOT_READY"
    EXTERNAL_ONEBOT_NOT_CONNECTED = "EXTERNAL_ONEBOT_NOT_CONNECTED"
    READY = "RUNTIME_PLATFORM_READY"


@dataclass(frozen=True, slots=True)
class PersistentConfigurationReadiness:
    """Redacted readiness derived only from the authoritative configuration."""

    persistent_config_parseable: bool
    configured_platform_count: int
    enabled_platform_count: int
    aiocqhttp_configured_count: int
    aiocqhttp_enabled_count: int
    status: PersistentConfigurationStatus

    @classmethod
    def from_production_config(
        cls, config_path: Path | None = None
    ) -> PersistentConfigurationReadiness:
        """Read the production configuration without applying migrations or writes.

        Args:
            config_path: Optional test-only override for the authoritative path.

        Returns:
            A redacted persistent configuration classification.
        """
        try:
            if config_path is None:
                config = AstrBotConfig.load_read_only()
            else:
                config = AstrBotConfig.load_read_only(str(config_path))
        except (FileNotFoundError, OSError, ValueError):
            return cls(
                False,
                0,
                0,
                0,
                0,
                PersistentConfigurationStatus.CONFIGURATION_INVALID,
            )
        except Exception:
            return cls(
                False,
                0,
                0,
                0,
                0,
                PersistentConfigurationStatus.CONFIGURATION_INVALID,
            )
        return cls.from_mapping(config)

    @classmethod
    def from_mapping(cls, config: Any) -> PersistentConfigurationReadiness:
        """Classify one already-loaded configuration without returning its content.

        Args:
            config: Parsed configuration mapping from the production loader.

        Returns:
            A redacted persistent configuration classification.
        """
        if not isinstance(config, dict):
            return cls(
                False,
                0,
                0,
                0,
                0,
                PersistentConfigurationStatus.CONFIGURATION_INVALID,
            )
        platforms = config.get("platform")
        if not isinstance(platforms, list):
            return cls(
                False,
                0,
                0,
                0,
                0,
                PersistentConfigurationStatus.CONFIGURATION_INVALID,
            )
        configured = len(platforms)
        enabled = sum(
            isinstance(platform, dict) and platform.get("enable") is True
            for platform in platforms
        )
        aiocqhttp = [
            platform
            for platform in platforms
            if isinstance(platform, dict) and platform.get("type") == "aiocqhttp"
        ]
        aiocqhttp_enabled = sum(
            platform.get("enable") is True for platform in aiocqhttp
        )
        if configured == 0 or not aiocqhttp:
            status = PersistentConfigurationStatus.PLATFORM_CONFIGURATION_MISSING
        elif aiocqhttp_enabled == 0:
            status = PersistentConfigurationStatus.PLATFORM_DISABLED
        else:
            status = PersistentConfigurationStatus.READY
        return cls(
            True,
            configured,
            enabled,
            len(aiocqhttp),
            aiocqhttp_enabled,
            status,
        )


@dataclass(frozen=True, slots=True)
class RuntimePlatformReadiness:
    """Redacted readiness derived only from initialized runtime observations."""

    runtime_platform_count: int
    aiocqhttp_instance_created: bool
    listener_6199_ready: bool
    onebot_connected: bool
    status: RuntimePlatformStatus

    @classmethod
    def from_platform_manager(
        cls,
        platform_manager: Any | None,
        *,
        runtime_initialized: bool,
        listener_6199_ready: bool,
        onebot_connected: bool,
    ) -> RuntimePlatformReadiness:
        """Read runtime platform state only after PlatformManager initialization.

        Args:
            platform_manager: The initialized production platform manager, if any.
            runtime_initialized: Whether platform initialization completed.
            listener_6199_ready: Whether the reverse-WebSocket listener is bound.
            onebot_connected: Whether the current OneBot session is connected.

        Returns:
            A runtime-only readiness classification.
        """
        if not runtime_initialized or platform_manager is None:
            return cls.from_observation(runtime_initialized=False)
        try:
            platforms = tuple(platform_manager.get_insts())
            aiocqhttp_created = any(
                platform.meta().name == "aiocqhttp" for platform in platforms
            )
        except (AttributeError, TypeError):
            platforms = ()
            aiocqhttp_created = False
        return cls.from_observation(
            runtime_initialized=True,
            runtime_platform_count=len(platforms),
            aiocqhttp_instance_created=aiocqhttp_created,
            listener_6199_ready=listener_6199_ready,
            onebot_connected=onebot_connected,
        )

    @classmethod
    def from_observation(
        cls,
        *,
        runtime_initialized: bool,
        runtime_platform_count: int = 0,
        aiocqhttp_instance_created: bool = False,
        listener_6199_ready: bool = False,
        onebot_connected: bool = False,
    ) -> RuntimePlatformReadiness:
        """Classify runtime-only observations without reading configuration.

        Args:
            runtime_initialized: Whether PlatformManager initialization completed.
            runtime_platform_count: Number of instantiated runtime platforms.
            aiocqhttp_instance_created: Whether an aiocqhttp object exists.
            listener_6199_ready: Whether the configured listener is bound.
            onebot_connected: Whether the external OneBot session is connected.

        Returns:
            A runtime-only readiness classification.
        """
        count = max(0, runtime_platform_count)
        if not runtime_initialized:
            status = RuntimePlatformStatus.RUNTIME_NOT_STARTED
        elif not aiocqhttp_instance_created:
            status = RuntimePlatformStatus.RUNTIME_PLATFORM_INSTANCE_NOT_CREATED
        elif not listener_6199_ready:
            status = RuntimePlatformStatus.LISTENER_NOT_READY
        elif not onebot_connected:
            status = RuntimePlatformStatus.EXTERNAL_ONEBOT_NOT_CONNECTED
        else:
            status = RuntimePlatformStatus.READY
        return cls(
            count,
            aiocqhttp_instance_created,
            listener_6199_ready,
            onebot_connected,
            status,
        )
