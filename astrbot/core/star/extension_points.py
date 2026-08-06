"""Small internal registry for stable plugin-to-plugin extension calls."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class ExtensionPointSelection(StrEnum):
    """Supported implementation selection policies."""

    SINGLE_HIGHEST_PRIORITY = "SINGLE_HIGHEST_PRIORITY"


class ExtensionPointRegistrationError(ValueError):
    """Raised when an extension registration is invalid or duplicated."""


class ExtensionPointUnavailableError(LookupError):
    """Raised when no executable implementation can resolve a point."""


class ExtensionPointStaleImplementationError(RuntimeError):
    """Raised when the resolved implementation changed before invocation."""


@dataclass(frozen=True)
class RegistrationHandle:
    """Opaque handle returned when an implementation is registered.

    Args:
        point_name: Registered extension point.
        source_plugin_id: Owning plugin identifier.
        plugin_epoch: Owner epoch for this live plugin instance.
        implementation_revision: Revision unique within the point.
    """

    point_name: str
    source_plugin_id: str
    plugin_epoch: int
    implementation_revision: int


@dataclass
class ExtensionPointImplementation:
    """Runtime implementation metadata owned by the extension registry."""

    point_name: str
    source_plugin_id: str
    callback: Callable[..., Awaitable[Any]]
    priority: int
    plugin_epoch: int
    implementation_revision: int
    enabled: bool = True
    healthy: bool = True

    @property
    def handle(self) -> RegistrationHandle:
        """Return the stable registration handle for this implementation."""

        return RegistrationHandle(
            self.point_name,
            self.source_plugin_id,
            self.plugin_epoch,
            self.implementation_revision,
        )


class ExtensionPointRegistry:
    """Registry for explicitly supported internal extension calls.

    The registry has no discovery, loading, hook dispatch, or delivery role.
    PluginManager remains responsible for plugin instances and lifecycle.
    """

    _SUPPORTED_POINTS = {
        "presentation.reply_renderer": ExtensionPointSelection.SINGLE_HIGHEST_PRIORITY
    }

    def __init__(self) -> None:
        self._implementations: dict[str, list[ExtensionPointImplementation]] = {}
        self._plugin_epochs: dict[str, int] = {}
        self._next_revision = 0
        self._lock = asyncio.Lock()

    async def register(
        self,
        point_name: str,
        callback: Callable[..., Awaitable[Any]],
        *,
        source_plugin_id: str,
        priority: int = 0,
        enabled: bool = True,
        healthy: bool = True,
    ) -> RegistrationHandle:
        """Register one internal extension implementation.

        Args:
            point_name: Supported point to implement.
            callback: Awaitable extension callback.
            source_plugin_id: Stable owner identifier.
            priority: Higher values win single-implementation selection.
            enabled: Whether the implementation may be selected.
            healthy: Whether the implementation may be selected.

        Returns:
            Handle required for selective unregistration.

        Raises:
            ExtensionPointRegistrationError: Invalid point, callback, or duplicate.
        """

        if point_name not in self._SUPPORTED_POINTS:
            raise ExtensionPointRegistrationError(
                f"Unsupported extension point: {point_name}"
            )
        if not source_plugin_id:
            raise ExtensionPointRegistrationError("source_plugin_id is required")
        if not callable(callback):
            raise ExtensionPointRegistrationError("callback must be callable")
        async with self._lock:
            implementations = self._implementations.setdefault(point_name, [])
            if any(
                item.source_plugin_id == source_plugin_id for item in implementations
            ):
                raise ExtensionPointRegistrationError(
                    f"Duplicate extension registration: {point_name} by {source_plugin_id}"
                )
            epoch = self._plugin_epochs.get(source_plugin_id, 0) + 1
            self._plugin_epochs[source_plugin_id] = epoch
            self._next_revision += 1
            implementation = ExtensionPointImplementation(
                point_name=point_name,
                source_plugin_id=source_plugin_id,
                callback=callback,
                priority=priority,
                plugin_epoch=epoch,
                implementation_revision=self._next_revision,
                enabled=enabled,
                healthy=healthy,
            )
            implementations.append(implementation)
            implementations.sort(
                key=lambda item: (
                    -item.priority,
                    item.source_plugin_id,
                    item.implementation_revision,
                )
            )
            return implementation.handle

    async def unregister(self, handle: RegistrationHandle) -> bool:
        """Unregister an exact implementation handle.

        Args:
            handle: Handle returned by :meth:`register`.

        Returns:
            Whether an implementation was removed.
        """

        async with self._lock:
            implementations = self._implementations.get(handle.point_name, [])
            retained = [item for item in implementations if item.handle != handle]
            if len(retained) == len(implementations):
                return False
            if retained:
                self._implementations[handle.point_name] = retained
            else:
                self._implementations.pop(handle.point_name, None)
            return True

    async def unregister_plugin(self, source_plugin_id: str) -> int:
        """Remove every extension registered by one unloading plugin.

        Args:
            source_plugin_id: Plugin lifecycle owner being removed.

        Returns:
            Count of removed implementations.
        """

        async with self._lock:
            removed = 0
            for point_name, implementations in list(self._implementations.items()):
                retained = [
                    item
                    for item in implementations
                    if item.source_plugin_id != source_plugin_id
                ]
                removed += len(implementations) - len(retained)
                if retained:
                    self._implementations[point_name] = retained
                else:
                    self._implementations.pop(point_name, None)
            return removed

    async def resolve(self, point_name: str) -> ExtensionPointImplementation | None:
        """Resolve the current highest-priority enabled, healthy implementation.

        Args:
            point_name: Extension point to resolve.

        Returns:
            Selected implementation, or ``None`` when unavailable.
        """

        async with self._lock:
            for implementation in self._implementations.get(point_name, []):
                if implementation.enabled and implementation.healthy:
                    return implementation
        return None

    async def invoke(
        self, point_name: str, *args: Any, **kwargs: Any
    ) -> tuple[Any, ExtensionPointImplementation]:
        """Resolve and invoke an implementation with targeted stale validation.

        Args:
            point_name: Extension point to invoke.
            *args: Callback positional arguments.
            **kwargs: Callback keyword arguments.

        Returns:
            Callback result and the exact implementation used.

        Raises:
            ExtensionPointUnavailableError: No runnable implementation exists.
            ExtensionPointStaleImplementationError: Resolved target changed before call.
        """

        implementation = await self.resolve(point_name)
        if implementation is None:
            raise ExtensionPointUnavailableError(point_name)
        async with self._lock:
            active = next(
                (
                    item
                    for item in self._implementations.get(point_name, [])
                    if item.handle == implementation.handle
                    and item.enabled
                    and item.healthy
                ),
                None,
            )
        if active is None:
            raise ExtensionPointStaleImplementationError(point_name)
        returned = active.callback(*args, **kwargs)
        if inspect.isawaitable(returned):
            returned = await returned
        return returned, active

    async def shadow_records(self) -> list[dict[str, Any]]:
        """Return read-only renderer records for Capability Index shadow mode.

        Returns:
            Detached record dictionaries; callbacks and plugin instances are omitted.
        """

        async with self._lock:
            return [
                {
                    "capability_id": implementation.point_name,
                    "capability_type": "RENDERER",
                    "capability_name": implementation.point_name,
                    "source_plugin_id": implementation.source_plugin_id,
                    "registered": True,
                    "enabled": implementation.enabled,
                    "healthy": implementation.healthy,
                    "plugin_epoch": implementation.plugin_epoch,
                    "capability_revision": implementation.implementation_revision,
                    "metadata_completeness": "FULL",
                }
                for implementations in self._implementations.values()
                for implementation in implementations
            ]
