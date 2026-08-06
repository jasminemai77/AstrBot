"""Read-only, derived capability inventory for AstrBot registries."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, replace
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from astrbot.core import logger
from astrbot.core.agent.mcp_client import MCPTool

from .star import star_map
from .star_handler import star_handlers_registry

if TYPE_CHECKING:
    from .context import Context


class CapabilityType(StrEnum):
    """Supported read-only capability categories."""

    LLM_TOOL = "LLM_TOOL"
    COMMAND = "COMMAND"
    EVENT_HANDLER = "EVENT_HANDLER"
    PROVIDER = "PROVIDER"
    RENDERER = "RENDERER"
    TRANSFORMER = "TRANSFORMER"
    BACKGROUND_JOB = "BACKGROUND_JOB"
    PLATFORM_ACTION = "PLATFORM_ACTION"
    MEMORY_TOOL = "MEMORY_TOOL"
    MCP_TOOL = "MCP_TOOL"
    WEB_API = "WEB_API"


@dataclass(frozen=True)
class CapabilityRecord:
    """Detached capability metadata; it never contains an executable object."""

    capability_id: str
    capability_type: str
    capability_name: str
    description: str
    source_plugin_id: str | None
    source_registry: str
    registered: bool
    plugin_loaded: bool
    plugin_enabled: bool
    dependency_ready: bool
    healthy: bool
    route_constraints: tuple[str, ...]
    agent_visible: bool
    system_visible: bool
    unavailable_reason: str | None
    metadata_completeness: str
    catalog_generation: int
    plugin_epoch: int | None
    capability_revision: int
    input_schema: dict[str, Any] | None
    output_schema: dict[str, Any] | None
    available: bool


class CapabilityIndex:
    """Build a detached inventory from current authoritative registries only."""

    def __init__(self) -> None:
        self._records: dict[str, CapabilityRecord] = {}
        self._catalog_generation = 0
        self._revisions: dict[str, int] = {}
        self._fingerprints: dict[str, str] = {}
        self._plugin_epochs: dict[str, int] = {}
        self._changes: tuple[dict[str, str], ...] = ()

    @staticmethod
    def _plugin_metadata(
        module_path: str, metadata_by_module: dict[str, Any]
    ) -> tuple[str | None, bool, bool, str]:
        """Resolve plugin state without retaining its instance.

        Args:
            module_path: Registered module path, if the source exposes one.

        Returns:
            Plugin id, loaded state, enabled state, and metadata completeness.
        """

        metadata = metadata_by_module.get(module_path) or star_map.get(module_path)
        if metadata is None:
            return None, False, False, "PARTIAL"
        plugin_id = (
            str(
                getattr(metadata, "name", None)
                or getattr(metadata, "root_dir_name", None)
                or ""
            )
            or None
        )
        # Context snapshots may intentionally expose only public plugin metadata.
        # Missing runtime fields are therefore unknown rather than proof that the
        # plugin is unloaded; complete StarMetadata retains the precise state.
        loaded = getattr(metadata, "star_cls", True) is not None
        enabled = bool(getattr(metadata, "activated", True))
        completeness = (
            "FULL"
            if hasattr(metadata, "star_cls") and hasattr(metadata, "activated")
            else "PARTIAL"
        )
        return plugin_id, loaded, enabled, completeness

    @staticmethod
    def _record_fingerprint(record: dict[str, Any]) -> str:
        """Fingerprint detached public metadata for revision tracking."""

        return hashlib.sha256(
            json.dumps(record, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()

    @staticmethod
    def _availability(
        *,
        registered: bool,
        plugin_loaded: bool,
        plugin_enabled: bool,
        dependency_ready: bool,
        healthy: bool,
        route_constraints: tuple[str, ...],
    ) -> tuple[bool, str | None]:
        """Apply the single availability rule required by the catalog."""

        if not registered:
            return False, "NOT_REGISTERED"
        if not plugin_loaded:
            return False, "PLUGIN_NOT_LOADED"
        if not plugin_enabled:
            return False, "PLUGIN_DISABLED"
        if not dependency_ready:
            return False, "DEPENDENCY_NOT_READY"
        if not healthy:
            return False, "HEALTH_UNAVAILABLE"
        if "ROUTE_DENIED" in route_constraints:
            return False, "ROUTE_DENIED"
        return True, None

    def _append(
        self,
        pending: list[dict[str, Any]],
        *,
        capability_id: str,
        capability_type: CapabilityType,
        capability_name: str,
        description: str,
        source_plugin_id: str | None,
        source_registry: str,
        registered: bool = True,
        plugin_loaded: bool = True,
        plugin_enabled: bool = True,
        dependency_ready: bool = True,
        healthy: bool = True,
        route_constraints: tuple[str, ...] = (),
        agent_visible: bool = False,
        system_visible: bool = True,
        metadata_completeness: str = "FULL",
        plugin_epoch: int | None = None,
        input_schema: dict[str, Any] | None = None,
        output_schema: dict[str, Any] | None = None,
    ) -> None:
        """Append only plain-data input to this single catalog builder."""

        available, unavailable_reason = self._availability(
            registered=registered,
            plugin_loaded=plugin_loaded,
            plugin_enabled=plugin_enabled,
            dependency_ready=dependency_ready,
            healthy=healthy,
            route_constraints=route_constraints,
        )
        pending.append(
            {
                "capability_id": capability_id,
                "capability_type": capability_type.value,
                "capability_name": capability_name,
                "description": description[:500],
                "source_plugin_id": source_plugin_id,
                "source_registry": source_registry,
                "registered": registered,
                "plugin_loaded": plugin_loaded,
                "plugin_enabled": plugin_enabled,
                "dependency_ready": dependency_ready,
                "healthy": healthy,
                "route_constraints": route_constraints,
                "agent_visible": agent_visible,
                "system_visible": system_visible,
                "unavailable_reason": unavailable_reason,
                "metadata_completeness": metadata_completeness,
                "plugin_epoch": plugin_epoch,
                "input_schema": dict(input_schema)
                if isinstance(input_schema, dict)
                else None,
                "output_schema": dict(output_schema)
                if isinstance(output_schema, dict)
                else None,
                "available": available,
            }
        )

    async def build(self, context: Context) -> tuple[CapabilityRecord, ...]:
        """Rebuild from registry snapshots without retaining the context.

        Args:
            context: Current AstrBot context used only for this build call.

        Returns:
            Immutable detached records for the current registry snapshot.
        """

        logger.info("CAPABILITY_INDEX_BUILD_BEGIN source_registry=ALL")
        pending: list[dict[str, Any]] = []
        get_all_stars = getattr(context, "get_all_stars", None)
        metadata_by_module = {
            str(getattr(metadata, "module_path", "") or ""): metadata
            for metadata in (get_all_stars() if callable(get_all_stars) else [])
            if str(getattr(metadata, "module_path", "") or "")
        }
        manager = context.get_llm_tool_manager()
        for tool in list(manager.func_list):
            name = str(getattr(tool, "name", "") or "").strip()
            if not name:
                continue
            module_path = str(getattr(tool, "handler_module_path", "") or "")
            plugin_id, loaded, enabled, completeness = self._plugin_metadata(
                module_path, metadata_by_module
            )
            tool_type = (
                CapabilityType.MCP_TOOL
                if isinstance(tool, MCPTool)
                else CapabilityType.MEMORY_TOOL
                if name in {"save_memory", "search_memory"}
                else CapabilityType.BACKGROUND_JOB
                if bool(getattr(tool, "is_background_task", False))
                else CapabilityType.LLM_TOOL
            )
            self._append(
                pending,
                capability_id=f"{tool_type.value.lower()}:{name}",
                capability_type=tool_type,
                capability_name=name,
                description=str(getattr(tool, "description", "") or ""),
                source_plugin_id=(
                    str(getattr(tool, "owner_plugin_id", "") or "") or plugin_id
                ),
                source_registry="FunctionToolManager",
                plugin_loaded=loaded if module_path else True,
                plugin_enabled=bool(getattr(tool, "active", True))
                and (enabled if module_path else True),
                dependency_ready=not bool(getattr(tool, "registration_stale", False)),
                agent_visible=(
                    tool_type is CapabilityType.LLM_TOOL
                    or (
                        tool_type is CapabilityType.MEMORY_TOOL
                        and bool(getattr(tool, "active", True))
                    )
                    or (
                        tool_type is CapabilityType.MCP_TOOL
                        and bool(getattr(tool, "active", True))
                    )
                ),
                metadata_completeness=completeness,
                plugin_epoch=(
                    int(getattr(tool, "plugin_instance_generation", 0) or 0) or None
                ),
                input_schema=getattr(tool, "parameters", None),
                output_schema=getattr(tool, "output_schema", None),
            )

        get_mcp_runtime = getattr(manager, "mcp_server_runtime", None)
        mcp_runtime = get_mcp_runtime() if callable(get_mcp_runtime) else {}
        for server_name, runtime in dict(mcp_runtime).items():
            self._append(
                pending,
                capability_id=f"mcp_server:{server_name}",
                capability_type=CapabilityType.MCP_TOOL,
                capability_name=str(server_name),
                description="Registered MCP service.",
                source_plugin_id=None,
                source_registry="FunctionToolManager.mcp_server_runtime",
                dependency_ready=not bool(getattr(runtime, "starting", False)),
                healthy=bool(getattr(runtime, "client", None)),
                agent_visible=False,
                metadata_completeness="PARTIAL",
            )

        for (
            implementation
        ) in await context.get_extension_point_registry().shadow_records():
            plugin_id = implementation.get("source_plugin_id")
            self._append(
                pending,
                capability_id=f"renderer:{implementation['capability_id']}:{plugin_id}",
                capability_type=CapabilityType.RENDERER,
                capability_name=str(implementation["capability_name"]),
                description="Registered reply presentation renderer.",
                source_plugin_id=plugin_id,
                source_registry="ExtensionPointRegistry",
                plugin_loaded=True,
                plugin_enabled=bool(implementation["enabled"]),
                healthy=bool(implementation["healthy"]),
                agent_visible=False,
                metadata_completeness=str(implementation["metadata_completeness"]),
                plugin_epoch=int(implementation["plugin_epoch"]),
            )

        for handler in star_handlers_registry:
            plugin_id, loaded, enabled, completeness = self._plugin_metadata(
                handler.handler_module_path, metadata_by_module
            )
            self._append(
                pending,
                capability_id=f"handler:{handler.handler_full_name}",
                capability_type=CapabilityType.EVENT_HANDLER,
                capability_name=handler.handler_name,
                description=str(handler.desc or "Registered event handler."),
                source_plugin_id=plugin_id,
                source_registry="StarHandlerRegistry",
                plugin_loaded=loaded,
                plugin_enabled=enabled and bool(handler.enabled),
                agent_visible=False,
                metadata_completeness=completeness,
            )
            for event_filter in handler.event_filters:
                get_names = getattr(event_filter, "get_complete_command_names", None)
                if not callable(get_names):
                    continue
                for command in get_names():
                    command_name = str(command).strip()
                    if command_name:
                        self._append(
                            pending,
                            capability_id=f"command:{handler.handler_full_name}:{command_name}",
                            capability_type=CapabilityType.COMMAND,
                            capability_name=command_name,
                            description=str(handler.desc or "Registered command."),
                            source_plugin_id=plugin_id,
                            source_registry="StarHandlerRegistry",
                            plugin_loaded=loaded,
                            plugin_enabled=enabled and bool(handler.enabled),
                            agent_visible=False,
                            metadata_completeness=completeness,
                        )

        get_all_providers = getattr(context, "get_all_providers", None)
        for provider in list(
            get_all_providers() if callable(get_all_providers) else []
        ):
            config = getattr(provider, "provider_config", {}) or {}
            provider_id = str(config.get("id", "") or "")
            if provider_id:
                self._append(
                    pending,
                    capability_id=f"provider:{provider_id}",
                    capability_type=CapabilityType.PROVIDER,
                    capability_name=provider_id,
                    description=f"Configured provider model {str(config.get('model', '') or '')}.",
                    source_plugin_id=None,
                    source_registry="ProviderManager",
                    plugin_loaded=True,
                    plugin_enabled=bool(config.get("enable", True)),
                    agent_visible=False,
                    metadata_completeness="FULL",
                )

        for route, _handler, methods, description in list(
            getattr(context, "registered_web_apis", [])
        ):
            self._append(
                pending,
                capability_id=f"web_api:{','.join(sorted(methods))}:{route}",
                capability_type=CapabilityType.WEB_API,
                capability_name=route,
                description=str(description or "Registered web API."),
                source_plugin_id=None,
                source_registry="Context.register_web_api",
                agent_visible=False,
                metadata_completeness="PARTIAL",
            )

        next_records: dict[str, CapabilityRecord] = {}
        changes: list[dict[str, str]] = []
        for item in pending:
            capability_id = item["capability_id"]
            plugin_id = item["source_plugin_id"]
            if plugin_id and item["plugin_epoch"] is None:
                item["plugin_epoch"] = self._plugin_epochs.setdefault(plugin_id, 1)
            fingerprint = self._record_fingerprint(item)
            previous = self._fingerprints.get(capability_id)
            if previous != fingerprint:
                self._revisions[capability_id] = (
                    self._revisions.get(capability_id, 0) + 1
                )
                change_kind = "ADDED" if previous is None else "CHANGED"
                changes.append({"kind": change_kind, "capability_id": capability_id})
                logger.info(
                    "CAPABILITY_RECORD_%s capability_type=%s source_registry=%s source_plugin_id=%s",
                    change_kind,
                    item["capability_type"],
                    item["source_registry"],
                    plugin_id or "NONE",
                )
            next_records[capability_id] = CapabilityRecord(
                **item,
                catalog_generation=self._catalog_generation + 1,
                capability_revision=self._revisions[capability_id],
            )
        for capability_id in self._records.keys() - next_records.keys():
            changes.append({"kind": "REMOVED", "capability_id": capability_id})
            logger.info("CAPABILITY_RECORD_REMOVED capability_id=%s", capability_id)
        if not changes:
            logger.info(
                "CAPABILITY_INDEX_BUILD_END catalog_generation=%s record_count=%s metadata_partial_count=%s",
                self._catalog_generation,
                len(self._records),
                sum(
                    record.metadata_completeness != "FULL"
                    for record in self._records.values()
                ),
            )
            return self.records()

        self._catalog_generation += 1
        self._records = next_records
        self._fingerprints = {
            capability_id: self._record_fingerprint(
                {
                    key: value
                    for key, value in asdict(record).items()
                    if key not in {"catalog_generation", "capability_revision"}
                }
            )
            for capability_id, record in next_records.items()
        }
        self._changes = tuple(changes)
        logger.info(
            "CAPABILITY_GENERATION_CHANGED catalog_generation=%s change_count=%s",
            self._catalog_generation,
            len(changes),
        )
        logger.info(
            "CAPABILITY_INDEX_BUILD_END catalog_generation=%s record_count=%s metadata_partial_count=%s",
            self._catalog_generation,
            len(self._records),
            sum(
                record.metadata_completeness != "FULL"
                for record in self._records.values()
            ),
        )
        return self.records()

    def records(self) -> tuple[CapabilityRecord, ...]:
        """Return a stable detached record snapshot."""

        return tuple(
            sorted(self._records.values(), key=lambda item: item.capability_id)
        )

    def list_capabilities(self, **filters: Any) -> list[dict[str, Any]]:
        """Filter detached records without calling an implementation."""

        records = self.records()
        capability_type = str(filters.get("type", "") or "").upper()
        source_plugin_id = str(filters.get("source_plugin_id", "") or "")
        if capability_type:
            records = tuple(
                item for item in records if item.capability_type == capability_type
            )
        if filters.get("available_only"):
            records = tuple(item for item in records if item.available)
        if filters.get("agent_visible_only"):
            records = tuple(item for item in records if item.agent_visible)
        if source_plugin_id:
            records = tuple(
                item for item in records if item.source_plugin_id == source_plugin_id
            )
        limit = max(1, min(int(filters.get("limit", 50) or 50), 200))
        return [asdict(item) for item in records[:limit]]

    def search_capabilities(self, query: str, **filters: Any) -> list[dict[str, Any]]:
        """Search public record text using a local case-insensitive match."""

        query = str(query or "").strip().casefold()
        search_filters = dict(filters)
        limit = max(1, min(int(search_filters.pop("limit", 50) or 50), 200))
        records = self.list_capabilities(limit=200, **search_filters)
        if not query:
            return records[:limit]
        return [
            record
            for record in records
            if query
            in " ".join(
                (
                    record["capability_id"],
                    record["capability_name"],
                    record["description"],
                )
            ).casefold()
        ][:limit]

    def explain_capability(self, capability_id: str) -> dict[str, Any] | None:
        """Return one public capability record including availability reason."""

        record = self._records.get(str(capability_id))
        return asdict(record) if record is not None else None

    @property
    def catalog_generation(self) -> int:
        """Return the last published catalog generation."""

        return self._catalog_generation

    @property
    def changes(self) -> tuple[dict[str, str], ...]:
        """Return the latest detached capability change set."""

        return self._changes


CapabilityIndexShadowRecord = CapabilityRecord


class MinimalCapabilityIndexShadow:
    """Compatibility wrapper that builds a full detached capability snapshot."""

    def __init__(self, context: Context) -> None:
        self._context = context
        self._index = CapabilityIndex()

    async def records(self) -> list[CapabilityRecord]:
        """Return the current snapshot for prior Slice 1 callers."""

        records = await self._index.build(self._context)
        # Slice 1 exposed extension-point identifiers to its callers.  Keep
        # that read-only projection stable while the full index uses a unique
        # implementation identifier so multiple registered implementations do
        # not collide in the authoritative catalog.
        return [
            replace(record, capability_id=record.capability_name)
            if record.capability_type == CapabilityType.RENDERER.value
            else record
            for record in records
        ]

    async def structured_trace(self) -> dict[str, Any]:
        """Return trace-safe counts with no callbacks or plugin instances."""

        records = await self.records()
        return {
            "stage": "CAPABILITY_INDEX_SHADOW",
            "derived_only": True,
            "renderer_count": sum(
                item.capability_type == "RENDERER" for item in records
            ),
            "llm_tool_count": sum(
                item.capability_type == "LLM_TOOL" for item in records
            ),
            "records": records,
        }
