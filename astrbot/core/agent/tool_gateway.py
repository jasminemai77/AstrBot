from __future__ import annotations

import asyncio
import inspect
import time
import uuid
from collections import defaultdict, deque
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, field
from typing import Any

import jsonschema
import mcp

from astrbot import logger

from .evidence_store import get_agent_evidence_store
from .memory_pipeline_trace import object_hash as memory_trace_object_hash
from .memory_pipeline_trace import record as memory_trace_record
from .run_context import ContextWrapper
from .supervisor import completion_check_for_tool
from .tool import FunctionTool, ToolOutcome


@dataclass(frozen=True, slots=True)
class RunIdentity:
    """Complete identity of an Agent run that owns tool attempts.

    Args:
        trace_id: Stable trace identifier shared by the run and its attempts.
        run_id: Opaque run identifier within the runtime instance.
        runtime_instance_id: Runtime process identity that owns the run.

    Raises:
        ValueError: If any identity field is empty after trimming.
    """

    trace_id: str
    run_id: str
    runtime_instance_id: str

    def __post_init__(self) -> None:
        trace_id = str(self.trace_id).strip()
        run_id = str(self.run_id).strip()
        runtime_instance_id = str(self.runtime_instance_id).strip()
        if not trace_id:
            raise ValueError("trace_id must be non-empty")
        if not run_id:
            raise ValueError("run_id must be non-empty")
        if not runtime_instance_id:
            raise ValueError("runtime_instance_id must be non-empty")
        object.__setattr__(self, "trace_id", trace_id)
        object.__setattr__(self, "run_id", run_id)
        object.__setattr__(self, "runtime_instance_id", runtime_instance_id)


@dataclass(slots=True)
class ToolDescriptor:
    """Validated metadata exposed by the capability broker."""

    name: str
    description: str
    parameters: dict[str, Any]
    provider: str = "astrbot"
    plugin: str = ""
    risk: str = "R3"
    read_only: bool = False
    idempotent: bool = False
    resource_group: str = "plugin"
    fallback_group: str = ""
    evidence_requirements: list[str] = field(default_factory=list)
    output_schema: dict[str, Any] | None = None
    timeout_seconds: float = 120.0
    direct_send: bool = False
    active: bool = True

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-compatible capability descriptor."""

        return asdict(self)


class ToolContractError(ValueError):
    """Raised when a tool descriptor or argument contract is invalid."""


class ToolResourceScheduler:
    """Bounded async resource pools shared by every Agent tool invocation."""

    LIMITS = {
        "main_llm": 4,
        "fast": 1,
        "deep": 1,
        "realtime_search": 2,
        "browser": 2,
        "vision": 2,
        "vision_deep": 1,
        "office": 1,
        "plugin": 3,
    }

    def __init__(self) -> None:
        self._semaphores = {
            name: asyncio.Semaphore(limit) for name, limit in self.LIMITS.items()
        }
        self._session_locks: dict[str, asyncio.Lock] = {}
        self._failures: dict[str, deque[float]] = defaultdict(deque)
        self._breakers: dict[str, float] = {}

    @asynccontextmanager
    async def lease(self, tool: FunctionTool, session_id: str, timeout: float):
        """Acquire a resource and session lease immediately before execution.

        Args:
            tool: Tool whose resource metadata determines the pool.
            session_id: Unified message origin used for per-session ordering.
            timeout: Maximum queue wait in seconds.

        Yields:
            Nothing; the context owns and releases both leases.

        Raises:
            TimeoutError: If the resource or session queue exceeds the deadline.
            RuntimeError: If the tool circuit is open.
        """

        name = tool.name
        breaker_until = self._breakers.get(name, 0.0)
        if breaker_until > time.time():
            raise RuntimeError("tool_circuit_open")
        group = str(getattr(tool, "resource_group", "plugin") or "plugin")
        semaphore = self._semaphores.setdefault(
            group, asyncio.Semaphore(self.LIMITS.get("plugin", 3))
        )
        lock = None
        lock_acquired = False
        if session_id:
            lock = self._session_locks.setdefault(session_id, asyncio.Lock())
        bounded_timeout = max(0.1, min(float(timeout), 120.0))
        await asyncio.wait_for(semaphore.acquire(), timeout=bounded_timeout)
        try:
            if lock is not None:
                await asyncio.wait_for(lock.acquire(), timeout=bounded_timeout)
                lock_acquired = True
            yield
        finally:
            # Only the task that acquired a session lock may release it. A
            # timed-out waiter must never unlock the task currently executing.
            if lock is not None and lock_acquired:
                lock.release()
            semaphore.release()

    def observe(self, tool_name: str, status: str) -> None:
        """Update a five-minute per-tool circuit breaker from an outcome."""

        now = time.time()
        failures = self._failures[tool_name]
        while failures and now - failures[0] > 300:
            failures.popleft()
        if status in {"success", "direct_sent", "cancelled"}:
            failures.clear()
            self._breakers.pop(tool_name, None)
            return
        failures.append(now)
        if len(failures) >= 2:
            self._breakers[tool_name] = now + 300

    def snapshot(self) -> dict[str, Any]:
        """Return bounded scheduler and breaker metrics for diagnostics."""

        return {
            "resources": {
                name: {"limit": limit, "available": self._semaphores[name]._value}
                for name, limit in self.LIMITS.items()
            },
            "breakers": {
                name: max(0, int(until - time.time()))
                for name, until in self._breakers.items()
                if until > time.time()
            },
        }


class ToolGateway:
    """Single normalized invocation boundary for local and MCP tools."""

    scheduler = ToolResourceScheduler()

    @staticmethod
    def describe(tool: FunctionTool) -> ToolDescriptor:
        """Build a descriptor from a registered FunctionTool.

        Args:
            tool: Registered tool instance.

        Returns:
            Normalized descriptor used by discovery and planning.

        Raises:
            ToolContractError: If the name, description or JSON Schema is invalid.
        """

        name = str(getattr(tool, "name", "")).strip()
        description = str(getattr(tool, "description", "")).strip()
        parameters = getattr(tool, "parameters", None) or {
            "type": "object",
            "properties": {},
        }
        if not name:
            raise ToolContractError("tool name is empty")
        if not description:
            raise ToolContractError(f"tool {name!r} has an empty description")
        try:
            jsonschema.Draft202012Validator.check_schema(parameters)
        except jsonschema.SchemaError as exc:
            raise ToolContractError(f"tool {name!r} has invalid schema: {exc}") from exc
        output_schema = getattr(tool, "output_schema", None)
        if output_schema is not None:
            try:
                jsonschema.Draft202012Validator.check_schema(output_schema)
            except jsonschema.SchemaError as exc:
                raise ToolContractError(
                    f"tool {name!r} has invalid output schema: {exc}"
                ) from exc
        raw_evidence_requirements = getattr(tool, "evidence_requirements", None)
        if isinstance(raw_evidence_requirements, (list, tuple, set)):
            evidence_requirements = [
                str(item).strip()
                for item in raw_evidence_requirements
                if str(item).strip()
            ]
        else:
            # Older plugins may expose an unmaterialized Pydantic FieldInfo.
            evidence_requirements = []
        return ToolDescriptor(
            name=name,
            description=description[:4000],
            parameters=parameters,
            provider=str(getattr(tool, "provider", "astrbot") or "astrbot"),
            plugin=str(getattr(tool, "plugin", "") or ""),
            risk=str(getattr(tool, "risk", "R3") or "R3"),
            read_only=bool(getattr(tool, "read_only", False)),
            idempotent=bool(getattr(tool, "idempotent", False)),
            resource_group=str(getattr(tool, "resource_group", "plugin") or "plugin"),
            fallback_group=str(getattr(tool, "fallback_group", "") or ""),
            evidence_requirements=evidence_requirements,
            output_schema=output_schema,
            timeout_seconds=max(
                0.1, min(float(getattr(tool, "timeout_seconds", 120.0) or 120.0), 120.0)
            ),
            direct_send=bool(getattr(tool, "direct_send", False)),
            active=bool(getattr(tool, "active", True)),
        )

    @staticmethod
    def describe_by_name(name: str) -> ToolDescriptor:
        """Build a descriptor from a tool name for contract gate checks."""
        return ToolDescriptor(name=name, active=True)

    @staticmethod
    def validate_arguments(
        tool: FunctionTool, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        """Validate and return a copy of tool arguments.

        Args:
            tool: Registered tool with a JSON Schema.
            arguments: Model-provided arguments.

        Returns:
            A validated argument dictionary.

        Raises:
            ToolContractError: If the arguments do not satisfy the Schema.
        """

        if not isinstance(arguments, dict):
            raise ToolContractError("tool arguments must be an object")
        schema = getattr(tool, "parameters", None) or {
            "type": "object",
            "properties": {},
        }
        validator = jsonschema.Draft202012Validator(schema)
        errors = sorted(
            validator.iter_errors(arguments), key=lambda item: list(item.path)
        )
        if errors:
            detail = "; ".join(error.message for error in errors[:3])
            raise ToolContractError(f"invalid arguments for {tool.name}: {detail}")
        properties = schema.get("properties", {})
        if isinstance(properties, dict) and schema.get("additionalProperties") is False:
            return {key: arguments[key] for key in properties if key in arguments}
        return dict(arguments)

    @staticmethod
    def _normalize(value: Any) -> ToolOutcome:
        if isinstance(value, ToolOutcome):
            outcome = value
        elif isinstance(value, mcp.types.CallToolResult):
            has_content = bool(value.content or value.structuredContent)
            outcome = ToolOutcome(
                status=(
                    "failed" if value.isError else "success" if has_content else "empty"
                ),
                result=value,
                retryable=bool(value.isError or not has_content),
                error_code=(
                    "mcp_error"
                    if value.isError
                    else ""
                    if has_content
                    else "empty_result"
                ),
                result_status=(
                    "invalid" if value.isError else "valid" if has_content else "empty"
                ),
            )
        elif value is None:
            outcome = ToolOutcome(
                status="empty",
                retryable=True,
                error_code="empty_result",
                result_status="empty",
                diagnostics="Tool returned no value.",
                result=mcp.types.CallToolResult(
                    content=[
                        mcp.types.TextContent(
                            type="text",
                            text="error: tool returned no usable result",
                        )
                    ],
                    isError=True,
                ),
            )
        else:
            text = str(value).strip()
            outcome = ToolOutcome(
                status="success" if text else "empty",
                retryable=not bool(text),
                error_code="" if text else "empty_result",
                result_status="valid" if text else "empty",
                result=mcp.types.CallToolResult(
                    content=[
                        mcp.types.TextContent(
                            type="text", text=text or "error: empty result"
                        )
                    ],
                    isError=not bool(text),
                ),
            )
        if outcome.result is not None:
            outcome.content = "\n".join(
                str(getattr(item, "text", "") or "")
                for item in outcome.result.content
                if getattr(item, "text", None)
            )[:65536]
            # Preserve typed payloads supplied by local handlers. The display
            # CallToolResult may intentionally expose only a public summary.
            if outcome.structured_content is None:
                outcome.structured_content = outcome.result.structuredContent
        outcome.classify_result()
        return outcome

    @classmethod
    async def execute_resolved_tool_call(
        cls,
        *,
        executor: Callable[..., AsyncGenerator[Any, None]],
        resolved_call: Any,
        run_context: ContextWrapper[Any],
        run_identity: RunIdentity,
    ) -> ToolOutcome:
        """Execute one already-resolved tool without another name lookup.

        Args:
            executor: Production executor callback.
            resolved_call: Object exposing the selected tool and its arguments.
            run_context: Authenticated execution context.
            run_identity: Identity of the owning Agent run.

        Returns:
            The terminal normalized outcome for the exact selected tool.

        Raises:
            RuntimeError: If the resolved call lacks a tool or no outcome is produced.
        """

        tool = getattr(resolved_call, "tool", None)
        if tool is None:
            raise RuntimeError("RESOLVED_GATEWAY_ENTRY_NOT_REACHED")
        arguments = getattr(resolved_call, "arguments", None)
        if not isinstance(arguments, dict):
            raise RuntimeError("RESOLVED_GATEWAY_ENTRY_NOT_REACHED")
        final: ToolOutcome | None = None
        async for outcome in cls.invoke(
            executor,
            tool,
            run_context,
            run_identity=run_identity,
            **arguments,
        ):
            final = outcome
        if final is None:
            raise RuntimeError("RESOLVED_GATEWAY_ENTRY_NOT_REACHED")
        event = getattr(getattr(run_context, "context", None), "event", None)
        memory_trace_record(
            event,
            "GATEWAY_RESULT",
            gateway_authoritative_result_type=(
                type(final.structured_content).__name__
                if final.structured_content is not None
                else "MISSING"
            ),
            gateway_display_result_type=(
                type(final.result).__name__ if final.result is not None else "MISSING"
            ),
        )
        return final

    @classmethod
    async def invoke(
        cls,
        executor: Callable[..., AsyncGenerator[Any, None]],
        tool: FunctionTool,
        run_context: ContextWrapper[Any],
        *,
        run_identity: RunIdentity | None = None,
        standalone: bool = False,
        **arguments: Any,
    ) -> AsyncGenerator[ToolOutcome, None]:
        """Invoke one tool through validation, tracing and result normalization.

        Args:
            executor: Existing executor callback for compatibility with AstrBot.
            tool: Registered tool to execute.
            run_context: Authenticated Agent execution context.
            run_identity: Complete identity of an externally owned parent run.
            standalone: Whether Gateway must create and own a fallback run.
            **arguments: Model-provided tool arguments.

        Yields:
            One normalized terminal outcome after evidence and Attempt finalization.

        Raises:
            asyncio.CancelledError: If the invocation is cancelled after its
                Attempt has been finalized.
            ValueError: If neither a complete identity nor standalone mode is used.
        """

        event = getattr(getattr(run_context, "context", None), "event", None)
        is_memory_tool = str(getattr(tool, "name", "")) in {
            "save_memory",
            "search_memory",
        }
        if is_memory_tool:
            memory_trace_record(
                event,
                "GATEWAY_ENTERED",
                gateway_input_tool_hash=memory_trace_object_hash(event, tool),
                gateway_receives_tool_object=True,
                _increment="gateway_invocation_count",
            )
        store = get_agent_evidence_store()
        owned_run = False
        if run_identity is None:
            if not standalone:
                raise ValueError(
                    "run_identity is required unless standalone mode is explicit"
                )
            runtime_metadata = store.build_runtime_metadata()
            run_identity = RunIdentity(
                trace_id=f"trace-{uuid.uuid4().hex}",
                run_id=f"run-{uuid.uuid4().hex}",
                runtime_instance_id=runtime_metadata["runtime_instance_id"],
            )
            owned_run = store.start_run(
                trace_id=run_identity.trace_id,
                run_id=run_identity.run_id,
                runtime_instance_id=run_identity.runtime_instance_id,
                session_id=str(getattr(event, "unified_msg_origin", "standalone")),
                principal_id=str(
                    getattr(event, "get_sender_id", lambda: "standalone")()
                ),
                goal=str(getattr(event, "message_str", ""))[:4000],
                route="tool",
            )
            if not owned_run:
                raise RuntimeError("failed to create standalone AgentRun")

        trace_id = run_identity.trace_id
        run_id = run_identity.run_id
        runtime_instance_id = run_identity.runtime_instance_id
        try:
            attempt_id = store.start_attempt(
                trace_id=trace_id,
                run_id=run_id,
                runtime_instance_id=runtime_instance_id,
                tool_name=tool.name,
                tool_version=str(getattr(tool, "version", "unknown") or "unknown"),
                arguments=arguments,
            )
        except Exception:
            if owned_run:
                store.cancel_run(trace_id, reason="attempt_start_failed")
            raise

        store.update_phase(trace_id, "RUNNING_TOOL")
        arguments_hash = store._hash(arguments)
        started_monotonic = time.monotonic()
        final: ToolOutcome | None = None
        cancelled_error: asyncio.CancelledError | None = None

        try:
            if not bool(getattr(tool, "active", True)):
                final = ToolOutcome(
                    status="failed",
                    result_status="unavailable",
                    retryable=False,
                    error_code="tool_unavailable",
                    diagnostics="The requested tool is not registered or active.",
                    result=mcp.types.CallToolResult(
                        content=[
                            mcp.types.TextContent(
                                type="text",
                                text="error: requested tool is unavailable",
                            )
                        ],
                        isError=True,
                    ),
                )
            else:
                try:
                    valid_arguments = cls.validate_arguments(tool, arguments)
                except ToolContractError as exc:
                    final = ToolOutcome(
                        status="failed",
                        result_status="invalid",
                        retryable=False,
                        error_code="invalid_arguments",
                        diagnostics=str(exc)[:1000],
                        result=mcp.types.CallToolResult(
                            content=[
                                mcp.types.TextContent(type="text", text=f"error: {exc}")
                            ],
                            isError=True,
                        ),
                    )

            if final is None:
                session_id = str(getattr(event, "unified_msg_origin", "") or "")
                timeout = float(getattr(run_context, "tool_call_timeout", 120) or 120)
                timeout = min(
                    max(0.1, timeout),
                    max(
                        0.1,
                        min(
                            float(getattr(tool, "timeout_seconds", 120.0) or 120.0),
                            120.0,
                        ),
                    ),
                )
                arguments_hash = store._hash(valid_arguments)
                if event is not None and hasattr(event, "get_extra"):
                    call_counts = event.get_extra("agent_tool_call_counts", {})
                    if not isinstance(call_counts, dict):
                        call_counts = {}
                    call_key = f"{tool.name}:{arguments_hash}"
                    current_count = int(call_counts.get(call_key, 0) or 0)
                    breaker_open = (
                        cls.scheduler._breakers.get(tool.name, 0.0) > time.time()
                    )
                    if current_count >= 2 and not breaker_open:
                        final = ToolOutcome(
                            status="failed",
                            result_status="invalid",
                            retryable=False,
                            error_code="repeated_tool_call",
                            diagnostics=(
                                "The same tool and arguments were already attempted twice."
                            ),
                            result=mcp.types.CallToolResult(
                                content=[
                                    mcp.types.TextContent(
                                        type="text",
                                        text=(
                                            "error: repeated identical tool call blocked"
                                        ),
                                    )
                                ],
                                isError=True,
                            ),
                        )
                    else:
                        call_counts[call_key] = current_count + 1
                        event.set_extra("agent_tool_call_counts", call_counts)

            if final is None:
                try:
                    async with cls.scheduler.lease(tool, session_id, timeout):
                        yielded = False
                        async with asyncio.timeout(timeout):
                            stream = executor(tool, run_context, **valid_arguments)
                            if inspect.isawaitable(stream):
                                stream = await stream
                            async for raw in stream:
                                yielded = True
                                outcome = cls._normalize(raw)
                                if is_memory_tool:
                                    memory_trace_record(
                                        event,
                                        "GATEWAY_AUTHORITATIVE_DISPLAY_SEPARATED",
                                        gateway_authoritative_result_type=(
                                            type(outcome.structured_content).__name__
                                            if outcome.structured_content is not None
                                            else "MISSING"
                                        ),
                                        gateway_display_result_type=(
                                            type(outcome.result).__name__
                                            if outcome.result is not None
                                            else "MISSING"
                                        ),
                                    )
                                if (
                                    outcome.status == "success"
                                    and outcome.result is not None
                                    and getattr(tool, "output_schema", None)
                                    and outcome.result.structuredContent is not None
                                ):
                                    try:
                                        jsonschema.validate(
                                            outcome.result.structuredContent,
                                            tool.output_schema,
                                            cls=jsonschema.Draft202012Validator,
                                        )
                                    except jsonschema.ValidationError as exc:
                                        outcome = ToolOutcome(
                                            status="failed",
                                            result_status="invalid",
                                            retryable=bool(
                                                getattr(tool, "read_only", False)
                                            ),
                                            error_code="invalid_output",
                                            diagnostics=str(exc)[:1000],
                                            result=mcp.types.CallToolResult(
                                                content=[
                                                    mcp.types.TextContent(
                                                        type="text",
                                                        text=(
                                                            "error: tool output did not "
                                                            "match its schema"
                                                        ),
                                                    )
                                                ],
                                                isError=True,
                                            ),
                                        )
                                final = outcome
                        if not yielded:
                            final = cls._normalize(None)
                except RuntimeError as exc:
                    if str(exc) != "tool_circuit_open":
                        raise
                    final = ToolOutcome(
                        status="failed",
                        result_status="unavailable",
                        retryable=False,
                        error_code="tool_circuit_open",
                        diagnostics=(
                            "Tool is temporarily paused after repeated failures."
                        ),
                        result=mcp.types.CallToolResult(
                            content=[
                                mcp.types.TextContent(
                                    type="text",
                                    text=(
                                        "error: tool temporarily paused after repeated "
                                        "failures"
                                    ),
                                )
                            ],
                            isError=True,
                        ),
                    )
                except asyncio.TimeoutError:
                    final = ToolOutcome(
                        status="timeout",
                        result_status="invalid",
                        retryable=bool(getattr(tool, "read_only", False)),
                        error_code="tool_timeout",
                        diagnostics="Tool exceeded its queue or execution deadline.",
                        result=mcp.types.CallToolResult(
                            content=[
                                mcp.types.TextContent(
                                    type="text",
                                    text="error: tool queue/execution timeout",
                                )
                            ],
                            isError=True,
                        ),
                    )
        except asyncio.CancelledError as exc:
            final = ToolOutcome(
                status="cancelled",
                result_status="invalid",
                retryable=False,
                error_code="cancelled",
                diagnostics="Tool invocation cancelled.",
            )
            cancelled_error = exc
        except Exception as exc:  # noqa: BLE001
            logger.exception("Unified tool gateway failed for %s", tool.name)
            final = ToolOutcome(
                status="failed",
                result_status="invalid",
                retryable=bool(getattr(tool, "read_only", False)),
                error_code="tool_gateway_error",
                diagnostics=str(exc)[:1000],
                result=mcp.types.CallToolResult(
                    content=[
                        mcp.types.TextContent(
                            type="text", text=f"error: tool gateway failed: {exc!s}"
                        )
                    ],
                    isError=True,
                ),
            )

        if final is None:
            final = ToolOutcome(
                status="empty",
                result_status="empty",
                retryable=True,
                error_code="empty_result",
                diagnostics="Tool invocation produced no terminal outcome.",
            )
        final.trace_id = trace_id
        final.attempt_id = attempt_id
        final.arguments_hash = arguments_hash
        final.elapsed_ms = max(0, int((time.monotonic() - started_monotonic) * 1000))
        if final.result is not None:
            final.content = "\n".join(
                str(getattr(item, "text", "") or "")
                for item in final.result.content
                if getattr(item, "text", None)
            )[:65536]
            if final.structured_content is None:
                final.structured_content = final.result.structuredContent
        final.classify_result()
        if is_memory_tool:
            memory_trace_record(
                event,
                "GATEWAY_RETURNING",
                gateway_authoritative_result_type=(
                    type(final.structured_content).__name__
                    if final.structured_content is not None
                    else "MISSING"
                ),
                gateway_display_result_type=(
                    type(final.result).__name__ if final.result is not None else "MISSING"
                ),
            )
        output = final.result or {
            "content": final.content,
            "structured_content": final.structured_content,
        }
        evidence_created = False
        if (
            final.status == "success"
            and final.result_status == "valid"
            and (final.content or final.structured_content)
            and tool.name != "search_memory"
        ):
            source_url = ""
            if isinstance(final.structured_content, dict):
                source_url = str(final.structured_content.get("source_url", ""))[:500]
            try:
                evidence_id = store.record_evidence(
                    trace_id=trace_id,
                    attempt_id=attempt_id,
                    source_name=tool.name,
                    content=output,
                    source_url=source_url,
                    freshness="live",
                    confidence=1.0,
                )
                final.evidence_ids.append(evidence_id)
                evidence_created = True
            except Exception:  # noqa: BLE001
                logger.exception(
                    "Failed to record tool evidence for attempt %s", attempt_id
                )
        final.classify_result()
        final.result_valid = bool(
            final.result_status == "valid"
            and final.status == "success"
            and (evidence_created or tool.name == "search_memory")
        )
        if not final.result_valid and final.result_status == "valid":
            final.result_status = "unverified"
        store.finish_attempt(
            attempt_id=attempt_id,
            execution_status=final.status,
            result_status=final.result_status,
            result_valid=final.result_valid,
            delivery_status=final.delivery_status,
            execution_ms=final.elapsed_ms,
            error_code=final.error_code,
            output=output,
        )
        if final.error_code != "invalid_arguments":
            cls.scheduler.observe(tool.name, final.status)

        plan = (
            event.get_extra(
                "agent_tool_plan",
                event.get_extra("agent_control_tool_plan", {})
                if hasattr(event, "get_extra")
                else {},
            )
            if event is not None and hasattr(event, "get_extra")
            else {}
        )
        decision = completion_check_for_tool(final, tool, plan)
        if event is not None and hasattr(event, "set_extra"):
            event.set_extra("agent_completion_decision", decision.to_dict())
        if not decision.complete and final.status == "success":
            store.update_phase(trace_id, "OBSERVING", reason=decision.reason)
        if final.status not in {"success", "direct_sent"}:
            store.update_phase(
                trace_id,
                "OBSERVING",
                reason=final.error_code or final.status,
            )
        if owned_run:
            if final.status == "cancelled":
                store.cancel_run(trace_id, reason="standalone_tool_cancelled")
            else:
                store.finish_run(
                    trace_id,
                    final.status,
                    reason="standalone_tool_gateway",
                )

        if cancelled_error is not None:
            raise cancelled_error
        yield final
