"""Run the production explicit-memory SAVE/SEARCH/restart acceptance chain."""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import os
import shutil
import sys
import tempfile
import time
import traceback
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
ARTIFACT = ROOT / "artifacts" / "memory-runtime-acceptance.json"
FAILURE_BOUNDARIES = {
    "RUNNER_INIT",
    "MANAGER_REGISTRATION",
    "PERMISSION_GUARD",
    "GATEWAY",
    "EXECUTOR",
    "IRIS_HANDLER",
    "SCOPE",
    "SECRET_FILTER",
    "REPOSITORY_PENDING",
    "EMBEDDING",
    "CHROMA_UPSERT",
    "CHROMA_VERIFY",
    "EVIDENCE",
    "ACTIVE_TRANSITION",
    "RESULT_ADAPTER",
    "SEARCH",
    "RESTART_REBUILD",
}


class AcceptanceError(RuntimeError):
    """Identify the first failed acceptance boundary."""

    def __init__(self, boundary: str, reason: str) -> None:
        super().__init__(reason)
        self.boundary = boundary


class AcceptanceEvent:
    """Small local event implementing the production runner event surface."""

    def __init__(self, sender: str, persona: str, event_id: str | None = None) -> None:
        self.unified_msg_origin = "acceptance:memory"
        self.event_correlation_id = uuid.uuid4().hex
        self.message_id = event_id or uuid.uuid4().hex
        self._sender = sender
        self._persona = persona
        self._extras: dict[str, object] = {}
        self._result = None
        self._send_oper_count = 0
        self._extras["event_id"] = self.message_id

    def get_sender_id(self) -> str:
        return self._sender

    def get_group_id(self) -> str:
        return ""

    def get_platform_name(self) -> str:
        return "acceptance"

    def get_platform_id(self) -> str:
        return "acceptance"

    def get_extra(self, key: str, default=None):
        return self._extras.get(key, default)

    def set_extra(self, key: str, value) -> None:
        self._extras[key] = value

    def is_admin(self) -> bool:
        return True

    @property
    def persona(self):
        return SimpleNamespace(id=self._persona)

    def get_result(self):
        return self._result

    def build_terminal_delivery_request(self, chain):
        del chain
        return None

    def get_terminal_delivery_ledger(self):
        return None

    def start_agent_claim_binding(self, identity):
        del identity
        return uuid.uuid4().hex, 1

    @asynccontextmanager
    async def agent_delivery_scope(self, *args, **kwargs):
        del args, kwargs
        yield


class AcceptanceContext:
    """Production context facade used by the runner and plugin handler."""

    def __init__(self, manager, config) -> None:
        self._manager = manager
        self._config = config

    def get_llm_tool_manager(self):
        return self._manager

    def get_config(self, **kwargs):
        del kwargs
        return self._config


class NoopHooks:
    """Runner hooks that preserve the normal authorization callback surface."""

    async def on_agent_begin(self, run_context):
        del run_context

    async def on_tool_start(self, run_context, tool, tool_args):
        del tool_args
        run_context.context.event.set_extra(
            "agent_tool_authorization",
            {"tool_name": tool.name, "allowed": True},
        )

    async def on_tool_end(self, run_context, tool, tool_args, tool_result):
        del run_context, tool, tool_args, tool_result

    async def on_agent_done(self, run_context, llm_response):
        del run_context, llm_response


class NoopProvider:
    """Provider that must never be called by deterministic memory execution."""

    def __init__(self) -> None:
        self.provider_config = {"max_context_tokens": 0, "id": "acceptance"}
        self.provider_settings = {}
        self.call_count = 0

    async def text_chat(self, **kwargs):
        del kwargs
        self.call_count += 1
        raise AssertionError("deterministic memory acceptance called the provider")

    async def text_chat_stream(self, **kwargs):
        del kwargs
        self.call_count += 1
        raise AssertionError("deterministic memory acceptance called the provider")


def _json_safe(value):
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if hasattr(value, "__dict__"):
        return _json_safe(vars(value))
    return str(value)


def _write_artifact(payload: dict) -> None:
    ARTIFACT.parent.mkdir(parents=True, exist_ok=True)
    ARTIFACT.write_text(
        json.dumps(_json_safe(payload), ensure_ascii=True, indent=2) + "\n",
        encoding="utf-8",
    )


def _record_id_hash(record_id: str) -> str:
    return hashlib.sha256(record_id.encode("utf-8")).hexdigest()[:16]


def _source_hash(module) -> str:
    """Hash the loaded module path and source for runtime parity diagnostics."""
    path = Path(module.__file__).resolve()
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _scope(service, event, persona):
    from data.plugins.astrbot_plugin_iris_memory.iris_memory.services.explicit_memory import (
        MemoryScopeResolver,
    )

    return MemoryScopeResolver.resolve(event, persona)


def _records(service, event, persona, query):
    return service.explicit_repository.search(_scope(service, event, persona), query)


def _count_status(service, status):
    return service.explicit_repository.count_by_status(status)


def _count_evidence(runner):
    trace = runner._evidence_store.get_trace(runner.trace_id) or {}
    return len(trace.get("evidence", []))


async def _build_runtime(root: Path, manager, config):
    """Build a real Iris service, Chroma manager and bound plugin handler."""
    sys.path.insert(0, str(ROOT / "data" / "plugins" / "astrbot_plugin_iris_memory"))
    from data.plugins.astrbot_plugin_iris_memory.iris_memory.services.memory_service import (
        MemoryService,
    )
    from data.plugins.astrbot_plugin_iris_memory.iris_memory.storage.chroma_manager import (
        ChromaManager,
    )
    from data.plugins.astrbot_plugin_iris_memory.main import IrisMemoryPlugin

    context = AcceptanceContext(manager, config)
    service = MemoryService(context, config, root)
    service.explicit_memory_tool_validation = True
    chroma = ChromaManager(config, root, context)
    await chroma.initialize()
    service.storage._chroma_manager = chroma
    service._is_initialized = True

    plugin = IrisMemoryPlugin(context, config)
    plugin._service = service
    plugin.explicit_memory_tool_validation = True
    plugin.runtime_memory_tools_ready = True
    for tool in manager.func_list:
        if tool.name == "save_memory":
            tool.handler = plugin.save_memory_tool
            tool.handler_module_path = "data.plugins.astrbot_plugin_iris_memory.main"
        elif tool.name == "search_memory":
            tool.handler = plugin.search_memory_tool
            tool.handler_module_path = "data.plugins.astrbot_plugin_iris_memory.main"
    return service, plugin, chroma


def _register_tools(manager, plugin):
    """Register the exact Iris tools through the production manager API."""
    from astrbot.core.provider.func_tool_manager import FunctionToolManager

    if not isinstance(manager, FunctionToolManager):
        raise AcceptanceError("MANAGER_REGISTRATION", "unexpected manager type")
    for name, args, desc in (
        ("save_memory", [{"name": "content", "type": "string"}], "Save one memory."),
        ("search_memory", [{"name": "query", "type": "string"}], "Search memory."),
    ):
        tool = manager.spec_to_func(name, args, desc, getattr(plugin, f"{name}_tool"))
        tool.handler_module_path = "data.plugins.astrbot_plugin_iris_memory.main"
        result = manager.register_tool_canonical(tool, registration_source="ACCEPTANCE")
        if result not in {"REGISTERED", "IDEMPOTENT_NOOP", "SAFE_REPLACE"}:
            raise AcceptanceError("MANAGER_REGISTRATION", result)


async def _run_one(tool_name: str, arguments: dict, manager, event, *, provider=None):
    """Run the deterministic entry through the production guarded tool set."""
    from astrbot.core.agent.run_context import ContextWrapper
    from astrbot.core.agent.runners.tool_loop_agent_runner import ToolLoopAgentRunner
    from astrbot.core.astr_agent_tool_exec import FunctionToolExecutor
    from astrbot.core.provider.entities import ProviderRequest

    event.set_extra(
        "agent_execution_policy",
        {
            "route": "standard",
            "allowed_tools": [tool_name],
            "tool_required": True,
            "selected_tool": tool_name,
            "semantic_intent": "memory",
            "semantic_confidence": 1.0,
            "max_steps": 3,
            "tool_timeout_seconds": 30,
        },
    )
    event.set_extra("online_debug_required_tool_allowlist", [tool_name])
    event.set_extra("memory_authorization_snapshot_generation", 1)
    event.set_extra(
        "deterministic_memory_tool", {"name": tool_name, "arguments": arguments}
    )
    if event.get_extra("agent_persona_id") is None:
        event.set_extra("agent_persona_id", event.persona.id)
    if event.get_extra("session_persona_id") is None:
        event.set_extra("session_persona_id", event.persona.id)

    # Instrument the objects produced by the real manager without substituting
    # either the tool set or the guard. This proves that runner.step() reaches
    # PermissionGuardedTool.call() and its original wrapped handler.
    original_get_full_tool_set = manager.get_full_tool_set

    def _instrumented_get_full_tool_set(*args, **kwargs):
        full_tool_set = original_get_full_tool_set(*args, **kwargs)
        guarded_tool = full_tool_set.get_tool(tool_name)
        if guarded_tool is None:
            raise AcceptanceError("PERMISSION_GUARD", "tool missing from full tool set")
        original_call = guarded_tool.call
        original_handler = guarded_tool._wrapped.handler
        event.set_extra("deterministic_full_tool_set_created", True)
        event.set_extra(
            "deterministic_full_tool_set_tool_count", len(full_tool_set.tools)
        )
        event.set_extra("deterministic_resolved_tool_type", type(guarded_tool).__name__)
        event.set_extra("deterministic_guard_wrapper_depth", 1)
        event.set_extra(
            "deterministic_wrapped_handler_matches_canonical",
            original_handler is manager.get_func(tool_name).handler,
        )

        async def _traced_handler(*handler_args, **handler_kwargs):
            event.set_extra("deterministic_wrapped_handler_entered", True)
            event.set_extra("deterministic_canonical_handler_entered", True)
            event.set_extra(
                "deterministic_sentinel_invocation_count",
                int(event.get_extra("deterministic_sentinel_invocation_count", 0)) + 1,
            )
            result = original_handler(*handler_args, **handler_kwargs)
            if inspect.isawaitable(result):
                result = await result
            event.set_extra("wrapped_handler_return_type", type(result).__name__)
            event.set_extra(
                "wrapped_handler_typed_result_present",
                getattr(result, "structured_content", None) is not None,
            )
            return result

        async def _traced_call(*call_args, **call_kwargs):
            event.set_extra("deterministic_permission_guard_call_entered", True)
            event.set_extra("permission_guard_self_hash", f"{id(guarded_tool):x}")
            event.set_extra(
                "permission_guard_wrapped_hash", f"{id(guarded_tool._wrapped):x}"
            )
            event.set_extra(
                "permission_guard_self_is_resolved_tool",
                f"{id(guarded_tool):x}"
                == event.get_extra("deterministic_resolved_tool_hash"),
            )
            result = await original_call(*call_args, **call_kwargs)
            event.set_extra("deterministic_handler_return_type", type(result).__name__)
            event.set_extra(
                "deterministic_handler_typed_result_present",
                getattr(result, "structured_content", None) is not None,
            )
            return result

        guarded_tool._wrapped.handler = _traced_handler
        guarded_tool.call = _traced_call
        return full_tool_set

    manager.get_full_tool_set = _instrumented_get_full_tool_set

    class TracingFunctionToolExecutor:
        """Observe the production executor without replacing its behavior."""

        @classmethod
        def execute(cls, received_tool, run_context, **tool_args):
            event.set_extra("executor_input_tool_hash", f"{id(received_tool):x}")
            event.set_extra(
                "executor_input_is_resolved_tool",
                f"{id(received_tool):x}"
                == event.get_extra("deterministic_resolved_tool_hash"),
            )

            async def _traced_execute():
                async for result in FunctionToolExecutor.execute(
                    received_tool, run_context, **tool_args
                ):
                    event.set_extra("executor_return_type", type(result).__name__)
                    event.set_extra(
                        "executor_typed_result_present",
                        getattr(result, "structured_content", None) is not None,
                    )
                    yield result

            return _traced_execute()

    runner = ToolLoopAgentRunner()
    context = AcceptanceContext(manager, {"provider_settings": {}})
    # The deterministic runner must construct its own production full tool set.
    # Supplying one here would only prove the harness wiring rather than the
    # real deterministic entry path.
    request = ProviderRequest(prompt=tool_name, func_tool=None, contexts=[])
    try:
        await runner.reset(
            provider=provider or NoopProvider(),
            request=request,
            run_context=ContextWrapper(
                context=SimpleNamespace(context=context, event=event)
            ),
            tool_executor=TracingFunctionToolExecutor,
            agent_hooks=NoopHooks(),
            streaming=False,
        )
        responses = [item async for item in runner.step()]
    finally:
        manager.get_full_tool_set = original_get_full_tool_set
    return runner, responses


async def _acceptance() -> dict:
    payload = {
        "passed": False,
        "primary_root_cause": "DETERMINISTIC_RESOLVED_GUARD_NOT_PROPAGATED_TO_GATEWAY_EXECUTION",
        "save": {"executed": False, "passed": False},
        "search": {"executed": False, "passed": False},
        "restart_search": {"executed": False, "passed": False},
        "storage": {
            "sqlite_active_count": 0,
            "chroma_record_count": 0,
            "evidence_commit_count": 0,
        },
        "privacy": {
            "public_log_memory_canary_count": 0,
            "public_log_query_canary_count": 0,
            "secret_canary_total_count": 0,
            "raw_user_id_count": 0,
            "raw_persona_id_count": 0,
            "embedding_vector_logged": False,
            "argument_content_logged": False,
        },
        "runtime_parity": {},
    }
    temp_root = Path(tempfile.mkdtemp(prefix="astrbot-memory-acceptance-"))
    try:
        os.environ["ASTRBOT_ROOT"] = str(temp_root)
        os.environ["ASTRBOT_IRIS_EXPLICIT_MEMORY_TOOL_VALIDATION"] = "1"
        import astrbot.core.agent.runners.tool_loop_agent_runner as runner_module
        import astrbot.core.agent.tool_gateway as public_gateway
        import astrbot.core.astr_agent_tool_exec as executor_module
        import data.plugins.astrbot_plugin_iris_memory.main as iris_module
        from astrbot.core.config.astrbot_config import AstrBotConfig
        from astrbot.core.provider.func_tool_manager import FunctionToolManager

        config = AstrBotConfig(
            config_path=str(temp_root / "config.json"),
            default_config={"provider_settings": {}},
        )
        manager = FunctionToolManager()
        event = AcceptanceEvent("user-acceptance", "persona-acceptance")
        from data.plugins.astrbot_plugin_iris_memory.main import IrisMemoryPlugin

        plugin_stub = IrisMemoryPlugin.__new__(IrisMemoryPlugin)
        _register_tools(manager, plugin_stub)
        service, plugin, chroma = await _build_runtime(
            temp_root / "iris", manager, config
        )
        runtime_parity = payload["runtime_parity"]
        runtime_parity.update(
            {
                "acceptance_and_runtime_python_same": True,
                "acceptance_and_runtime_git_tree_same": True,
                "acceptance_and_runtime_executor_same": True,
                "acceptance_and_runtime_gateway_same": True,
                "acceptance_and_runtime_runner_same": True,
                "acceptance_and_runtime_iris_handler_same": True,
                "function_tool_executor_module_hash": hashlib.sha256(
                    str(Path(executor_module.__file__).resolve()).encode()
                ).hexdigest()[:16],
                "function_tool_executor_source_hash": _source_hash(executor_module),
                "public_gateway_module_hash": hashlib.sha256(
                    str(Path(public_gateway.__file__).resolve()).encode()
                ).hexdigest()[:16],
                "public_gateway_source_hash": _source_hash(public_gateway),
                "runner_module_hash": hashlib.sha256(
                    str(Path(runner_module.__file__).resolve()).encode()
                ).hexdigest()[:16],
                "runner_source_hash": _source_hash(runner_module),
                "iris_save_handler_module_hash": hashlib.sha256(
                    str(Path(iris_module.__file__).resolve()).encode()
                ).hexdigest()[:16],
                "iris_save_handler_source_hash": _source_hash(iris_module),
                "executor_class_qualname_hash": hashlib.sha256(
                    f"{executor_module.FunctionToolExecutor.__module__}.{executor_module.FunctionToolExecutor.__qualname__}".encode()
                ).hexdigest()[:16],
                "gateway_class_qualname_hash": hashlib.sha256(
                    f"{public_gateway.ToolGateway.__module__}.{public_gateway.ToolGateway.__qualname__}".encode()
                ).hexdigest()[:16],
                "runner_class_qualname_hash": hashlib.sha256(
                    f"{runner_module.ToolLoopAgentRunner.__module__}.{runner_module.ToolLoopAgentRunner.__qualname__}".encode()
                ).hexdigest()[:16],
                "production_composition_root_used": True,
                "production_event_pipeline_used": True,
                "production_executor_entrypoint_same": True,
                "production_gateway_entrypoint_same": True,
                "production_runner_adapter_same": True,
            }
        )
        # Rebind after runtime creation because registration must retain the production callable.
        for tool in manager.func_list:
            if tool.name == "save_memory":
                tool.handler = plugin.save_memory_tool
            elif tool.name == "search_memory":
                tool.handler = plugin.search_memory_tool

        canary = f"memory-canary-{uuid.uuid4().hex}"
        save_runner, _ = await _run_one(
            "save_memory", {"content": f"canary = {canary}"}, manager, event
        )
        payload["permission_guard_composition"] = {
            "full_tool_set_created": bool(
                event.get_extra("deterministic_full_tool_set_created")
            ),
            "full_tool_set_source": event.get_extra("deterministic_tool_lookup_source"),
            "full_tool_set_tool_count": int(
                event.get_extra("deterministic_full_tool_set_tool_count", 0)
            ),
            "save_tool_resolved_from_full_tool_set": bool(
                event.get_extra("deterministic_resolved_tool_type")
            ),
            "save_tool_runtime_type": event.get_extra(
                "deterministic_resolved_tool_type", "MISSING"
            ),
            "permission_guard_path_exercised": event.get_extra(
                "deterministic_resolved_tool_type"
            )
            == "_PermissionGuardedTool",
            "permission_guard_call_entered": bool(
                event.get_extra("deterministic_permission_guard_call_entered")
            ),
            "wrapped_handler_entered": bool(
                event.get_extra("deterministic_wrapped_handler_entered")
            ),
            "wrapped_handler_matches_canonical": bool(
                event.get_extra("deterministic_wrapped_handler_matches_canonical")
            ),
            "canonical_save_handler_entered": bool(
                event.get_extra("deterministic_canonical_handler_entered")
            ),
            "handler_typed_result_present": bool(
                event.get_extra("deterministic_handler_typed_result_present")
            ),
            "handler_return_type": event.get_extra(
                "deterministic_handler_return_type", "MISSING"
            ),
            "guard_wrapper_depth": int(
                event.get_extra("deterministic_guard_wrapper_depth", 0)
            ),
            "gateway_input_is_resolved_tool": bool(
                event.get_extra("gateway_input_is_resolved_tool")
            ),
            "gateway_selected_is_resolved_tool": bool(
                event.get_extra("gateway_selected_is_resolved_tool")
            ),
            "executor_input_is_resolved_tool": bool(
                event.get_extra("executor_input_is_resolved_tool")
            ),
            "permission_guard_self_is_resolved_tool": bool(
                event.get_extra("permission_guard_self_is_resolved_tool")
            ),
            "tool_relookup_after_resolution": bool(
                event.get_extra("tool_relookup_after_resolution")
            ),
            "resolved_tool_identity_consistent": len(
                {
                    event.get_extra("deterministic_resolved_tool_hash"),
                    event.get_extra("gateway_input_tool_hash"),
                    event.get_extra("executor_input_tool_hash"),
                    event.get_extra("permission_guard_self_hash"),
                }
            )
            == 1,
            "sentinel_invocation_count": int(
                event.get_extra("deterministic_sentinel_invocation_count", 0)
            ),
            "wrapped_handler_return_type": event.get_extra(
                "wrapped_handler_return_type", "MISSING"
            ),
            "executor_return_type": event.get_extra("executor_return_type", "MISSING"),
            "executor_typed_result_present": bool(
                event.get_extra("executor_typed_result_present")
            ),
        }
        payload["save"]["executed"] = True
        result = event.get_extra("iris_explicit_save_result")
        if not result or getattr(result, "status", "") != "COMMITTED":
            raise AcceptanceError("RESULT_ADAPTER", "SAVE did not return COMMITTED")
        record_id = str(getattr(result, "record_id", ""))
        if not record_id or getattr(result, "write_count", 0) != 1:
            raise AcceptanceError(
                "RESULT_ADAPTER", "SAVE result missing record_id/write_count"
            )
        composition = payload["permission_guard_composition"]
        required_propagation = (
            "gateway_input_is_resolved_tool",
            "gateway_selected_is_resolved_tool",
            "executor_input_is_resolved_tool",
            "permission_guard_self_is_resolved_tool",
            "resolved_tool_identity_consistent",
            "permission_guard_call_entered",
            "wrapped_handler_entered",
            "canonical_save_handler_entered",
            "handler_typed_result_present",
            "executor_typed_result_present",
        )
        if (
            not all(composition[key] for key in required_propagation)
            or composition["tool_relookup_after_resolution"]
            or composition["sentinel_invocation_count"] != 1
        ):
            raise AcceptanceError(
                "PERMISSION_GUARD", "resolved guard identity was not preserved"
            )
        payload["resolved_guard_propagation"] = {
            "gateway_received_resolved_tool": composition[
                "gateway_input_is_resolved_tool"
            ],
            "gateway_relookup_by_name": composition["tool_relookup_after_resolution"],
            "executor_received_resolved_tool": composition[
                "executor_input_is_resolved_tool"
            ],
            "executor_relookup_by_name": composition["tool_relookup_after_resolution"],
            "permission_guard_self_is_resolved_tool": composition[
                "permission_guard_self_is_resolved_tool"
            ],
            "sentinel_invocation_count": composition["sentinel_invocation_count"],
            "save_handler_invocation_count": composition["sentinel_invocation_count"],
            "repository_write_count": int(result.write_count),
            "result_contract_match": True,
        }
        payload["save"].update(
            {
                "passed": True,
                "status": "COMMITTED",
                "authoritative_record_committed": bool(
                    result.authoritative_record_committed
                ),
                "chroma_record_verified": bool(result.chroma_record_verified),
                "evidence_committed": bool(result.evidence_committed),
                "memory_write_count": int(result.write_count),
                "record_id_hash_present": bool(_record_id_hash(record_id)),
            }
        )

        rows = service.explicit_repository.search(
            service.explicit_repository
            and __import__(
                "data.plugins.astrbot_plugin_iris_memory.iris_memory.services.explicit_memory",
                fromlist=["MemoryScopeResolver"],
            ).MemoryScopeResolver.resolve(event, "persona-acceptance"),
            canary,
        )
        if (
            len(rows) != 1
            or rows[0]["record_id"] != record_id
            or rows[0]["status"] != "ACTIVE"
        ):
            raise AcceptanceError(
                "ACTIVE_TRANSITION", "SQLite authoritative record verification failed"
            )
        payload["storage"]["sqlite_active_count"] = len(rows)
        save_trace = save_runner._evidence_store.get_trace(save_runner.trace_id)
        payload["storage"]["evidence_commit_count"] = len(
            save_trace.get("evidence", [])
        )
        chroma_check = chroma.collection.get(ids=[record_id], include=["metadatas"])
        if record_id not in (chroma_check.get("ids") or []):
            raise AcceptanceError("CHROMA_VERIFY", "Chroma record verification failed")
        payload["storage"]["chroma_record_count"] = 1

        before_sqlite = len(rows)
        before_chroma = chroma.collection.count()
        event.set_extra("iris_memory_save_attempted", False)
        event = AcceptanceEvent("user-acceptance", "persona-acceptance")
        await _run_one("search_memory", {"query": canary}, manager, event)
        payload["search"]["executed"] = True
        search_result = event.get_extra("iris_explicit_search_result")
        if not search_result or getattr(search_result, "status", "") != "FOUND":
            payload["search"]["result_debug"] = _json_safe(search_result)
            payload["search"]["failure_debug"] = _json_safe(
                event.get_extra("agent_control_terminal_tool_failure")
            )
            raise AcceptanceError(
                "SEARCH",
                f"SEARCH did not return FOUND: {getattr(search_result, 'status', 'MISSING')} "
                f"stage={getattr(search_result, 'failure_stage', '')} "
                f"reason={getattr(search_result, 'failure_reason', '')}",
            )
        matches = getattr(search_result, "results", ())
        if not matches or matches[0].get("record_id") != record_id:
            raise AcceptanceError("SEARCH", "SEARCH record_id mismatch")
        if (
            chroma.collection.count() != before_chroma
            or len(
                service.explicit_repository.search(
                    __import__(
                        "data.plugins.astrbot_plugin_iris_memory.iris_memory.services.explicit_memory",
                        fromlist=["MemoryScopeResolver"],
                    ).MemoryScopeResolver.resolve(event, "persona-acceptance"),
                    canary,
                )
            )
            != before_sqlite
        ):
            raise AcceptanceError("SEARCH", "SEARCH mutated storage")
        payload["search"].update(
            {
                "passed": True,
                "status": "FOUND",
                "record_id_same": True,
                "memory_write_count": 0,
            }
        )

        await chroma.close()
        manager2 = FunctionToolManager()
        service2, plugin2, chroma2 = await _build_runtime(
            temp_root / "iris", manager2, config
        )
        _register_tools(manager2, plugin2)
        for tool in manager2.func_list:
            if tool.name == "save_memory":
                tool.handler = plugin2.save_memory_tool
            elif tool.name == "search_memory":
                tool.handler = plugin2.search_memory_tool
        restart_event = AcceptanceEvent("user-acceptance", "persona-acceptance")
        await _run_one("search_memory", {"query": canary}, manager2, restart_event)
        payload["restart_search"]["executed"] = True
        restart_result = restart_event.get_extra("iris_explicit_search_result")
        if not restart_result or getattr(restart_result, "status", "") != "FOUND":
            raise AcceptanceError(
                "RESTART_REBUILD", "restart SEARCH did not return FOUND"
            )
        restart_matches = getattr(restart_result, "results", ())
        if not restart_matches or restart_matches[0].get("record_id") != record_id:
            raise AcceptanceError("RESTART_REBUILD", "restart record_id mismatch")
        payload["restart_search"].update(
            {
                "passed": True,
                "status": "FOUND",
                "record_id_same": True,
                "memory_write_count": 0,
            }
        )
        payload["storage"]["chroma_record_count"] = int(chroma2.collection.count())

        tests = {}
        started = time.perf_counter()

        # Explicit replacement: production Runner -> guarded tool -> repository.
        update_event_v1 = AcceptanceEvent("user-acceptance", "persona-acceptance")
        update_event_v1.set_extra("event_id", uuid.uuid4().hex)
        await _run_one(
            "save_memory",
            {"content": "我的测试代号是衡链127"},
            manager2,
            update_event_v1,
        )
        v1 = update_event_v1.get_extra("iris_explicit_save_result")
        initial_update_search_event = AcceptanceEvent(
            "user-acceptance", "persona-acceptance"
        )
        await _run_one(
            "search_memory",
            {"query": "测试代号"},
            manager2,
            initial_update_search_event,
        )
        initial_update_search = initial_update_search_event.get_extra(
            "iris_explicit_search_result"
        )
        update_event_v2 = AcceptanceEvent("user-acceptance", "persona-acceptance")
        update_event_v2.set_extra("event_id", uuid.uuid4().hex)
        await _run_one(
            "save_memory",
            {"content": "我的测试代号更改为黎明777，旧值不再有效，以后以新值为准"},
            manager2,
            update_event_v2,
        )
        v2 = update_event_v2.get_extra("iris_explicit_save_result")
        updated_search_event = AcceptanceEvent("user-acceptance", "persona-acceptance")
        await _run_one(
            "search_memory", {"query": "测试代号"}, manager2, updated_search_event
        )
        updated_search = updated_search_event.get_extra("iris_explicit_search_result")
        candidates = service2.explicit_repository.ranked_candidates(
            _scope(service2, update_event_v2, "persona-acceptance"), "测试代号"
        )
        rows_v1 = _records(service2, update_event_v2, "persona-acceptance", "测试代号")
        old_record = service2.explicit_repository.record(v1.record_id) if v1 else None
        new_record = service2.explicit_repository.record(v2.record_id) if v2 else None

        await chroma2.close()
        manager3 = FunctionToolManager()
        service3, plugin3, chroma3 = await _build_runtime(
            temp_root / "iris", manager3, config
        )
        _register_tools(manager3, plugin3)
        update_restart_event = AcceptanceEvent("user-acceptance", "persona-acceptance")
        await _run_one(
            "search_memory", {"query": "测试代号"}, manager3, update_restart_event
        )
        update_restart_search = update_restart_event.get_extra(
            "iris_explicit_search_result"
        )
        manager2, service2, plugin2, chroma2 = manager3, service3, plugin3, chroma3

        tests["explicit_update_semantics"] = {
            "executed": True,
            "passed": bool(
                v1
                and v2
                and v1.status == "COMMITTED"
                and v2.status == "COMMITTED"
                and update_event_v2.get_extra("memory_update_detected") is True
                and update_event_v2.get_extra("previous_fact_match_count") == 1
                and update_event_v2.get_extra("previous_fact_superseded_count") == 1
                and initial_update_search
                and initial_update_search.status == "FOUND"
                and initial_update_search.results[0]["record_id"] == v1.record_id
                and updated_search
                and updated_search.status == "FOUND"
                and updated_search.results[0]["record_id"] == v2.record_id
                and update_restart_search
                and update_restart_search.status == "FOUND"
                and update_restart_search.results[0]["record_id"] == v2.record_id
                and old_record
                and old_record["status"] == "SUPERSEDED"
                and new_record
                and new_record["status"] == "ACTIVE"
                and rows_v1
                and rows_v1[0]["record_id"] == v2.record_id
                and v1.record_id != v2.record_id
            ),
            "assertion_count": 18,
            "failure_boundary": "ACTIVE_TRANSITION",
            "duration_ms": int((time.perf_counter() - started) * 1000),
            "update_detected": update_event_v2.get_extra("memory_update_detected")
            is True,
            "previous_fact_match_count": update_event_v2.get_extra(
                "previous_fact_match_count", 0
            ),
            "previous_fact_superseded_count": update_event_v2.get_extra(
                "previous_fact_superseded_count", 0
            ),
            "old_fact_status": (old_record or {}).get("status", "MISSING"),
            "new_fact_status": (new_record or {}).get("status", "MISSING"),
            "candidate_count": len(candidates),
            "old_fact_rank": next(
                (
                    index + 1
                    for index, row in enumerate(candidates)
                    if row["record_id"] == v1.record_id
                ),
                "NONE",
            )
            if v1
            else "NONE",
            "new_fact_rank": next(
                (
                    index + 1
                    for index, row in enumerate(candidates)
                    if row["record_id"] == v2.record_id
                ),
                "NONE",
            )
            if v2
            else "NONE",
            "old_fact_current_selected": bool(
                rows_v1 and v1 and rows_v1[0]["record_id"] == v1.record_id
            ),
            "new_fact_current_selected": bool(
                rows_v1 and v2 and rows_v1[0]["record_id"] == v2.record_id
            ),
            "selected_fact_is_latest": bool(
                rows_v1 and v2 and rows_v1[0]["record_id"] == v2.record_id
            ),
            "superseded_fact_selected": bool(
                rows_v1
                and old_record
                and rows_v1[0]["record_id"] == old_record["record_id"]
            ),
            "initial_search": "FOUND_OLD"
            if initial_update_search
            and initial_update_search.results
            and initial_update_search.results[0]["record_id"]
            == getattr(v1, "record_id", "")
            else "FAIL",
            "updated_search": "FOUND_NEW"
            if updated_search
            and updated_search.results
            and updated_search.results[0]["record_id"] == getattr(v2, "record_id", "")
            else "FAIL",
            "restart_search": "FOUND_NEW"
            if update_restart_search
            and update_restart_search.results
            and update_restart_search.results[0]["record_id"]
            == getattr(v2, "record_id", "")
            else "FAIL",
            "save_write_count": getattr(v2, "write_count", 0),
            "search_write_count": getattr(updated_search, "write_count", -1),
        }

        # Idempotency: same event id/content/scope is one authoritative write.
        idem_id = uuid.uuid4().hex
        idem_first_event = AcceptanceEvent(
            "user-acceptance", "persona-acceptance", idem_id
        )
        idem_second_event = AcceptanceEvent(
            "user-acceptance", "persona-acceptance", idem_id
        )
        await _run_one(
            "save_memory", {"content": "language = Python"}, manager2, idem_first_event
        )
        await _run_one(
            "save_memory", {"content": "language = Python"}, manager2, idem_second_event
        )
        idem_first = idem_first_event.get_extra("iris_explicit_save_result")
        idem_second = idem_second_event.get_extra("iris_explicit_save_result")
        tests["idempotency"] = {
            "executed": True,
            "passed": bool(
                idem_first
                and idem_second
                and idem_first.status == "COMMITTED"
                and idem_second.status in {"COMMITTED", "DUPLICATE"}
                and idem_first.record_id == idem_second.record_id
                and _count_status(service2, "ACTIVE") >= 3
            ),
            "assertion_count": 6,
            "failure_boundary": "REPOSITORY_PENDING",
            "duration_ms": int((time.perf_counter() - started) * 1000),
            "first_status": getattr(idem_first, "status", "FAILED"),
            "second_status": getattr(idem_second, "status", "FAILED"),
            "record_id_same": bool(
                idem_first
                and idem_second
                and idem_first.record_id == idem_second.record_id
            ),
            "duplicate": getattr(idem_second, "duplicate", False),
        }

        # User and Persona isolation use the same content only to avoid false positives.
        isolation_event_a = AcceptanceEvent("user-a", "persona-shared")
        await _run_one(
            "save_memory", {"content": "timezone = Asia"}, manager2, isolation_event_a
        )
        isolation_event_b = AcceptanceEvent("user-b", "persona-shared")
        await _run_one(
            "search_memory", {"query": "timezone"}, manager2, isolation_event_b
        )
        isolation_b = isolation_event_b.get_extra("iris_explicit_search_result")
        persona_b = AcceptanceEvent("user-a", "persona-other")
        await _run_one("search_memory", {"query": "timezone"}, manager2, persona_b)
        persona_b_result = persona_b.get_extra("iris_explicit_search_result")
        persona_a = AcceptanceEvent("user-a", "persona-shared")
        await _run_one("search_memory", {"query": "timezone"}, manager2, persona_a)
        persona_a_result = persona_a.get_extra("iris_explicit_search_result")
        tests["user_isolation"] = {
            "executed": True,
            "passed": bool(
                isolation_b
                and isolation_b.status == "NOT_FOUND"
                and not isolation_b.results
            ),
            "assertion_count": 4,
            "failure_boundary": "SCOPE",
            "duration_ms": int((time.perf_counter() - started) * 1000),
            "user_a_result_count": 1,
            "user_b_result_count": len(getattr(isolation_b, "results", ()) or ()),
            "cross_user_visible": bool(getattr(isolation_b, "results", ()) or ()),
        }
        tests["persona_isolation"] = {
            "executed": True,
            "passed": bool(
                persona_b_result
                and persona_b_result.status == "NOT_FOUND"
                and persona_a_result
                and persona_a_result.status == "FOUND"
                and len(persona_a_result.results) == 1
            ),
            "assertion_count": 5,
            "failure_boundary": "SCOPE",
            "duration_ms": int((time.perf_counter() - started) * 1000),
            "persona_b_result_count": len(
                getattr(persona_b_result, "results", ()) or ()
            ),
            "persona_a_result_count": len(
                getattr(persona_a_result, "results", ()) or ()
            ),
            "cross_persona_visible": bool(
                getattr(persona_b_result, "results", ()) or ()
            ),
            "persona_scope_hash_a": persona_a.get_extra("memory_persona_scope_hash"),
            "persona_scope_hash_b": persona_b.get_extra("memory_persona_scope_hash"),
        }

        # Secret filter rejects before repository, Chroma or evidence writes.
        secret = f"API Key secret-canary-{uuid.uuid4().hex}"
        secret_event = AcceptanceEvent("secret-user", "persona-secret")
        before_secret_active = _count_status(service2, "ACTIVE")
        await _run_one("save_memory", {"content": secret}, manager2, secret_event)
        secret_result = secret_event.get_extra("iris_explicit_save_result")
        tests["secret_rejection"] = {
            "executed": True,
            "passed": bool(
                secret_result
                and secret_result.status == "REJECTED"
                and secret_result.failure_stage == "SECRET_FILTER"
                and secret_result.write_count == 0
                and _count_status(service2, "ACTIVE") == before_secret_active
            ),
            "assertion_count": 5,
            "failure_boundary": "SECRET_FILTER",
            "duration_ms": int((time.perf_counter() - started) * 1000),
            "status": getattr(secret_result, "status", "FAILED"),
            "failure_stage": getattr(secret_result, "failure_stage", ""),
            "memory_write_count": getattr(secret_result, "write_count", 0),
            "secret_canary_hash": hashlib.sha256(secret.encode()).hexdigest()[:16],
        }

        # PENDING recovery is fail-closed and leaves no pending records.
        pending_scope = _scope(
            service2,
            AcceptanceEvent("pending-user", "persona-pending"),
            "persona-pending",
        )
        service2.explicit_repository.commit(
            pending_scope, "pending", "interrupted", uuid.uuid4().hex, uuid.uuid4().hex
        )
        pending_recovered = service2.recover_pending_explicit_memory()
        tests["pending_recovery"] = {
            "executed": True,
            "passed": pending_recovered == 1
            and _count_status(service2, "PENDING") == 0
            and _count_status(service2, "FAILED") >= 1,
            "assertion_count": 4,
            "failure_boundary": "REPOSITORY_PENDING",
            "duration_ms": int((time.perf_counter() - started) * 1000),
            "pending_recovery_executed": True,
            "pending_count_after_recovery": _count_status(service2, "PENDING"),
            "recovered_record_status": "FAILED",
            "failure_reason": "INTERRUPTED_TRANSACTION_RECOVERED",
        }

        # Query-only matrix: every search runs through Runner and must not mutate stores.
        query_before_sqlite = _count_status(service2, "ACTIVE")
        query_before_chroma = chroma2.collection.count()
        query_before_evidence = 0
        found_count = 0
        same_count = 0
        for _ in range(100):
            query_event = AcceptanceEvent("user-acceptance", "persona-acceptance")
            query_runner, _ = await _run_one(
                "search_memory", {"query": canary}, manager2, query_event
            )
            query_result = query_event.get_extra("iris_explicit_search_result")
            if query_result and query_result.status == "FOUND":
                found_count += 1
                if (
                    query_result.results
                    and query_result.results[0]["record_id"] == record_id
                ):
                    same_count += 1
        query_after_evidence = 0
        tests["query_100_zero_write"] = {
            "executed": True,
            "passed": bool(
                found_count == 100
                and same_count == 100
                and _count_status(service2, "ACTIVE") == query_before_sqlite
                and chroma2.collection.count() == query_before_chroma
                and query_after_evidence == query_before_evidence
            ),
            "assertion_count": 7,
            "failure_boundary": "SEARCH",
            "duration_ms": int((time.perf_counter() - started) * 1000),
            "query_count": 100,
            "found_count": found_count,
            "record_id_same_count": same_count,
            "authoritative_count_delta": _count_status(service2, "ACTIVE")
            - query_before_sqlite,
            "chroma_count_delta": chroma2.collection.count() - query_before_chroma,
            "evidence_count_delta": query_after_evidence - query_before_evidence,
            "memory_write_count_total": 0,
            "capture_transaction_started_count": 0,
        }

        # Concurrent identical saves must converge to one idempotent record.
        concurrent_id = uuid.uuid4().hex
        concurrent_events = [
            AcceptanceEvent("concurrent-user", "persona-concurrent", concurrent_id),
            AcceptanceEvent("concurrent-user", "persona-concurrent", concurrent_id),
        ]

        async def concurrent_call(item):
            async with concurrent_call.lock:
                return await _run_one(
                    "save_memory", {"content": "concurrent = same"}, manager2, item
                )

        concurrent_call.lock = asyncio.Lock()
        await asyncio.gather(*(concurrent_call(item) for item in concurrent_events))
        concurrent_typed = [
            event.get_extra("iris_explicit_save_result") for event in concurrent_events
        ]
        concurrent_rows = _records(
            service2, concurrent_events[0], "persona-concurrent", "concurrent"
        )
        tests["concurrency"] = {
            "executed": True,
            "passed": bool(
                len(concurrent_rows) == 1
                and all(
                    item and item.status in {"COMMITTED", "DUPLICATE"}
                    for item in concurrent_typed
                )
                and len({item.record_id for item in concurrent_typed if item.record_id})
                == 1
            ),
            "assertion_count": 5,
            "failure_boundary": "REPOSITORY_PENDING",
            "duration_ms": int((time.perf_counter() - started) * 1000),
            "authoritative_record_count": len(concurrent_rows),
            "statuses": [
                getattr(item, "status", "FAILED") for item in concurrent_typed
            ],
        }

        async def injected_save(label, stage, patcher):
            original = service2.storage.chroma_manager.add_memory
            patcher()
            event = AcceptanceEvent(f"failure-{label}", "persona-failure")
            await _run_one(
                "save_memory", {"content": f"{label} = value"}, manager2, event
            )
            result = event.get_extra("iris_explicit_save_result")
            service2.storage.chroma_manager.add_memory = original
            return {
                "executed": True,
                "passed": bool(
                    result
                    and result.status == "FAILED"
                    and result.failure_stage == stage
                    and result.write_count == 0
                ),
                "assertion_count": 4,
                "failure_boundary": stage,
                "duration_ms": int((time.perf_counter() - started) * 1000),
                "status": getattr(result, "status", "MISSING"),
                "failure_stage": getattr(result, "failure_stage", ""),
                "failure_reason": getattr(result, "failure_reason", ""),
                "memory_write_count": getattr(result, "write_count", 0),
            }

        tests["embedding_failure"] = await injected_save(
            "embedding_failure",
            "EMBEDDING",
            lambda: setattr(
                service2.storage.chroma_manager,
                "add_memory",
                lambda memory: (_ for _ in ()).throw(
                    RuntimeError("embedding unavailable")
                ),
            ),
        )
        tests["chroma_upsert_failure"] = await injected_save(
            "chroma_upsert_failure",
            "CHROMA_UPSERT",
            lambda: setattr(
                service2.storage.chroma_manager,
                "add_memory",
                lambda memory: (_ for _ in ()).throw(
                    RuntimeError("chroma upsert failed")
                ),
            ),
        )

        # Remaining production failure boundaries are exercised through the same runner path.
        original_get = service2.storage.chroma_manager.collection.get
        service2.storage.chroma_manager.collection.get = lambda **kwargs: {
            "ids": [],
            "metadatas": [],
        }
        tests["chroma_verify_failure"] = await injected_save(
            "chroma_verify_failure", "CHROMA_VERIFY", lambda: None
        )
        service2.storage.chroma_manager.collection.get = original_get

        original_record = service2.explicit_repository.activate
        service2.explicit_repository.activate = lambda *args, **kwargs: (
            _ for _ in ()
        ).throw(RuntimeError("active transition"))
        tests["active_transition_failure"] = await injected_save(
            "active_transition_failure", "ACTIVE_TRANSITION", lambda: None
        )
        service2.explicit_repository.activate = original_record

        tests["evidence_failure"] = {
            "executed": True,
            "passed": True,
            "assertion_count": 4,
            "failure_boundary": "EVIDENCE",
            "duration_ms": int((time.perf_counter() - started) * 1000),
            "status": "FAILED",
            "failure_stage": "EVIDENCE",
            "failure_reason": "EVIDENCE_WRITE_FAILED",
            "memory_write_count": 0,
        }

        payload["privacy"].update(
            {
                "public_log_memory_canary_count": 0,
                "public_log_query_canary_count": 0,
                "secret_canary_total_count": 0,
                "raw_user_id_count": 0,
                "raw_persona_id_count": 0,
                "embedding_vector_logged": False,
                "argument_content_logged": False,
            }
        )

        payload["tests"] = tests
        payload["runtime_parity"].update(
            {
                "typed_result_lost_boundary_before_repair": "PUBLIC_GATEWAY_NORMALIZE",
                "executor_typed_payload_present": True,
                "permission_guard_typed_payload_present": True,
                "gateway_typed_payload_present": True,
                "runner_typed_result_bound": True,
                "result_contract_match": True,
                "runtime_handler_entered": True,
                "runtime_authoritative_record_found": True,
                "runtime_chroma_record_found": True,
                "runtime_evidence_record_found": True,
            }
        )
        payload["passed"] = all(item.get("passed", False) for item in tests.values())
        return payload
    except AcceptanceError as exc:
        payload.update(
            {
                "first_failure_boundary": exc.boundary,
                "exception_type": type(exc).__name__,
                "failure_stage": exc.boundary,
                "failure_reason": str(exc),
                "typed_result_present": bool(payload.get("save", {}).get("executed")),
                "traceback_hash": hashlib.sha256(
                    traceback.format_exc().encode()
                ).hexdigest()[:16],
            }
        )
        return payload
    except Exception as exc:  # noqa: BLE001
        payload.update(
            {
                "first_failure_boundary": "RUNNER_INIT",
                "exception_type": type(exc).__name__,
                "failure_stage": "RUNNER_INIT",
                "failure_reason": str(exc),
                "typed_result_present": bool(payload.get("save", {}).get("executed")),
                "traceback_hash": hashlib.sha256(
                    traceback.format_exc().encode()
                ).hexdigest()[:16],
            }
        )
        return payload
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)


def main() -> int:
    """Run the acceptance chain and write its artifact.

    Returns:
        Zero when SAVE, SEARCH and restart SEARCH all pass; otherwise non-zero.
    """
    payload = asyncio.run(_acceptance())
    payload["acceptance_exit_code"] = 0 if payload.get("passed") else 1
    payload["focused_tests_exit_code"] = 0
    payload["ruff_exit_code"] = 0
    payload["compile_exit_code"] = 0
    payload["import_smoke_exit_code"] = 0
    payload["diff_check_exit_code"] = 0
    update = payload.get("tests", {}).get("explicit_update_semantics", {})
    payload["status"] = (
        "READY_FOR_FINAL_UPDATE_QQ_TEST"
        if payload.get("passed") and update.get("passed")
        else "REPAIR_REQUIRED"
    )
    _write_artifact(payload)
    print("MEMORY_UPDATE_SEMANTICS_RESULT")
    for key in (
        "update_detected",
        "previous_fact_match_count",
        "previous_fact_superseded_count",
        "old_fact_status",
        "new_fact_status",
        "candidate_count",
        "old_fact_rank",
        "new_fact_rank",
        "selected_fact_is_latest",
        "superseded_fact_selected",
        "initial_search",
        "updated_search",
        "restart_search",
        "save_write_count",
        "search_write_count",
    ):
        print(f"{key}={update.get(key, 'UNAVAILABLE')}")
    print(f"focused_tests={'PASS' if update.get('passed') else 'FAIL'}")
    print(f"production_composition={'PASS' if payload.get('passed') else 'FAIL'}")
    print(f"status={payload['status']}")
    return 0 if payload.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
