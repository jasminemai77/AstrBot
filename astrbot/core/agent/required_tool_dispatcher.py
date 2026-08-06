"""Mandatory capability-tool execution without a model-mediated tool call."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass, field
from typing import Any

from .route_execution_plan import CanonicalIntentFrame, RouteExecutionPlan
from .run_context import ContextWrapper
from .tool import FunctionTool, ToolOutcome
from .tool_gateway import RunIdentity, ToolGateway


@dataclass(frozen=True, slots=True)
class RequiredToolExecutionRequest:
    """One already-authorized mandatory tool operation.

    Args:
        plan: The committed execution authority.
        tool: The registered tool resolved by the integration layer.
        run_context: Authenticated context owned by the current event.
        run_identity: Identity for the evidence-backed ToolGateway invocation.
        intent: Detached intent data used only to fill documented arguments.
        query: Optional integration-supplied search text when the intent is empty.
    """

    plan: RouteExecutionPlan
    tool: FunctionTool
    run_context: ContextWrapper[Any]
    run_identity: RunIdentity
    intent: CanonicalIntentFrame | None = None
    query: str = ""


@dataclass(frozen=True, slots=True)
class RequiredToolExecutionResult:
    """Terminal result of a single mandatory tool dispatch.

    A failed result is deliberately terminal for this dispatcher.  Consumers
    must render its controlled failure and must not select another tool, native
    search, or a deeper reply provider as a fallback.
    """

    completed: bool
    dispatch_count: int
    tool_name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    outcome: ToolOutcome | None = None
    error_code: str = ""
    controlled_failure_reply: bool = False
    native_search_fallback: bool = False
    deep_model_fallback: bool = False

    @property
    def ok(self) -> bool:
        """Return whether the required tool produced a usable terminal outcome."""

        return (
            self.completed
            and self.outcome is not None
            and self.outcome.status == "success"
        )


class RequiredToolDispatcher:
    """Dispatch a committed mandatory tool through the sole Gateway boundary."""

    _CAPABILITY_TOOLS = {
        "list_capabilities",
        "search_capabilities",
        "explain_capability",
    }

    def __init__(
        self,
        *,
        tool_gateway: type[ToolGateway],
        tool_executor: Callable[..., AsyncGenerator[Any, None]],
    ) -> None:
        """Keep both production execution dependencies explicit and injectable.

        Args:
            tool_gateway: The authoritative normalized invocation boundary.
            tool_executor: Usually ``FunctionToolExecutor.execute``; it is never
                replaced with a plugin method by this dispatcher.
        """

        self._tool_gateway = tool_gateway
        self._tool_executor = tool_executor

    @staticmethod
    def _argument_value(plan: RouteExecutionPlan, name: str) -> str:
        """Read a committed string argument without trusting mutable event state."""

        return str(plan.tool_arguments().get(name, "")).strip()

    def _build_arguments(self, request: RequiredToolExecutionRequest) -> dict[str, Any]:
        """Build the fixed, schema-compatible capability discovery arguments.

        Args:
            request: Immutable mandatory operation request.

        Returns:
            Arguments for the exact planned capability operation.

        Raises:
            ValueError: If a search or explanation lacks its required target.
        """

        plan = request.plan
        name = plan.required_tool_name
        if name == "list_capabilities":
            raw_limit = self._argument_value(plan, "limit")
            try:
                limit = int(raw_limit) if raw_limit else 10
            except ValueError as exc:
                raise ValueError("invalid_list_limit") from exc
            return {"limit": max(1, min(limit, 200)), "agent_visible_only": True}
        if name == "search_capabilities":
            query = self._argument_value(plan, "query")
            if not query and request.intent is not None:
                query = (
                    request.intent.required_capability or request.intent.target_object
                ).strip()
            query = query or request.query.strip()
            if not query:
                raise ValueError("missing_capability_query")
            return {"query": query[:160], "available_only": False}
        if name == "explain_capability":
            capability_id = self._argument_value(plan, "capability_id")
            if not capability_id and request.intent is not None:
                capability_id = request.intent.required_capability.strip()
            capability_id = capability_id or request.query.strip()
            if not capability_id:
                raise ValueError("missing_capability_id")
            return {"capability_id": capability_id[:300]}
        raise ValueError("unsupported_required_tool")

    async def dispatch(
        self, request: RequiredToolExecutionRequest
    ) -> RequiredToolExecutionResult:
        """Execute the exact planned tool once and return a controlled outcome.

        Args:
            request: Immutable operation prepared by the route-plan consumer.

        Returns:
            A typed terminal result. Failures never schedule a fallback.
        """

        plan = request.plan
        tool_name = plan.required_tool_name
        if (
            plan.route_kind != "CAPABILITY_QUERY"
            or not plan.required_tool_mandatory
            or plan.tool_execution_authority != "FUNCTION_TOOL_MANAGER"
            or tool_name not in self._CAPABILITY_TOOLS
            or request.tool.name != tool_name
        ):
            return RequiredToolExecutionResult(
                completed=False,
                dispatch_count=0,
                tool_name=tool_name,
                error_code="REQUIRED_TOOL_NOT_AUTHORIZED",
                controlled_failure_reply=True,
            )
        try:
            arguments = self._build_arguments(request)
        except ValueError as exc:
            return RequiredToolExecutionResult(
                completed=False,
                dispatch_count=0,
                tool_name=tool_name,
                error_code=str(exc),
                controlled_failure_reply=True,
            )

        final: ToolOutcome | None = None
        try:
            async for outcome in self._tool_gateway.invoke(
                self._tool_executor,
                request.tool,
                request.run_context,
                run_identity=request.run_identity,
                **arguments,
            ):
                final = outcome
        except Exception:
            return RequiredToolExecutionResult(
                completed=False,
                dispatch_count=1,
                tool_name=tool_name,
                arguments=arguments,
                error_code="REQUIRED_TOOL_DISPATCH_FAILED",
                controlled_failure_reply=True,
            )

        completed = final is not None and final.status == "success"
        return RequiredToolExecutionResult(
            completed=completed,
            dispatch_count=1,
            tool_name=tool_name,
            arguments=arguments,
            outcome=final,
            error_code="" if completed else "REQUIRED_TOOL_FAILED",
            controlled_failure_reply=not completed,
        )
