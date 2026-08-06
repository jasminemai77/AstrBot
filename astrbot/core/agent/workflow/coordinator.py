"""Agent workflow coordinator owning the full Run lifecycle.

This module coordinates bounded production and shadow observations without
sharing mutable per-Run state between concurrent requests.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from astrbot import logger
from astrbot.core.agent.completion_check import (
    CompletionCheckInput,
    CompletionCheckResult,
    check_completion,
    snapshots_from_trace,
)
from astrbot.core.agent.context_assembler import ContextAssembler
from astrbot.core.agent.conversation_store import (
    ConversationEvent,
    ConversationEventStore,
)
from astrbot.core.agent.evidence_store import get_agent_evidence_store
from astrbot.core.agent.execution_plan import ExecutionPlan
from astrbot.core.agent.layered_memory import LayeredMemoryStore, MemoryType
from astrbot.core.agent.persona import PersonaPolicy, StyleValidator
from astrbot.core.agent.semantic_state import infer_semantic_state
from astrbot.core.agent.supervisor import AgentSupervisor, CompletionDecision
from astrbot.core.agent.tool import ToolOutcome
from astrbot.core.agent.tool_gateway import RunIdentity, ToolGateway
from astrbot.core.agent.watchdog import Watchdog
from astrbot.core.agent.workflow_recipe import RecipeCatalog

EXECUTOR_NOT_CONFIGURED = "EXECUTOR_NOT_CONFIGURED"
RUN_OWNERSHIP_NOT_ACQUIRED = "RUN_OWNERSHIP_NOT_ACQUIRED"
TERMINAL_WRITE_REJECTED = "TERMINAL_WRITE_REJECTED"
WORKFLOW_TIMED_OUT = "WORKFLOW_TIMED_OUT"


class RunPhase(StrEnum):
    RECEIVED = "RECEIVED"
    CONTEXT_ASSEMBLING = "CONTEXT_ASSEMBLING"
    SEMANTIC_PLANNING = "SEMANTIC_PLANNING"
    EXECUTION_PLANNING = "EXECUTION_PLANNING"
    POLICY_CHECKING = "POLICY_CHECKING"
    EXECUTING = "EXECUTING"
    VALIDATING = "VALIDATING"
    BUILDING_EVIDENCE = "BUILDING_EVIDENCE"
    COMPLETING = "COMPLETING"
    SENDING = "SENDING"
    TERMINAL = "TERMINAL"


class WorkflowMode(StrEnum):
    """Coordinator execution mode."""

    PRODUCTION = "production"
    SHADOW = "shadow"


@dataclass(slots=True)
class RunResult:
    """Normalized result produced by the workflow coordinator."""

    run_id: str = ""
    trace_id: str = ""
    terminal_status: str = ""
    final_status: str = ""
    completion_status: str = ""
    error_code: str = ""
    executed: bool = False
    shadow_status: str = ""
    response_text: str = ""
    evidence_ids: list[str] = field(default_factory=list)
    pending_job_ids: list[str] = field(default_factory=list)
    elapsed_ms: int = 0
    tool_outcome: ToolOutcome | None = None
    plan_executed: bool = False
    attempt_count: int = 0


@dataclass(slots=True)
class WorkflowRunContext:
    """Mutable lifecycle state isolated to one coordinator execution."""

    run_id: str
    trace_id: str
    runtime_instance_id: str
    mode: WorkflowMode
    watchdog: Watchdog
    result: RunResult
    plan: ExecutionPlan | None = None
    run_identity: RunIdentity | None = None
    owns_run: bool = False
    background_submission: bool = False
    pending_background_job_ids: list[str] = field(default_factory=list)


class AgentWorkflowCoordinator:
    """Coordinate production Runs and isolated shadow observations.

    The coordinator instance may be reused across requests. Per-Run plan,
    watchdog, result, and cancellation state live only in ``WorkflowRunContext``.
    """

    def __init__(self, *, enabled: bool = False, evidence_store: Any = None) -> None:
        """Initialize concurrency-safe coordinator dependencies.

        Args:
            enabled: Whether coordinator execution is enabled.
            evidence_store: Optional evidence store override used by tests.
        """

        self.enabled = enabled
        self._evidence_store = evidence_store or get_agent_evidence_store()
        self._conversation = ConversationEventStore()
        self._persona = PersonaPolicy()
        self._style = StyleValidator()
        self._memory = LayeredMemoryStore()
        self._recipes = RecipeCatalog()

    async def execute(
        self,
        *,
        run_id: str = "",
        session_id: str = "",
        principal_id: str = "",
        message_text: str = "",
        has_image: bool = False,
        has_audio: bool = False,
        policy: Any = None,
        context_assembler: ContextAssembler | None = None,
        executor: Any = None,
        mode: WorkflowMode | str,
    ) -> RunResult:
        """Execute one isolated workflow lifecycle.

        Args:
            run_id: Opaque run identifier, generated when empty.
            session_id: Unified message origin.
            principal_id: Requester identity.
            message_text: Raw user message text.
            has_image: Whether the message includes image attachments.
            has_audio: Whether the message includes audio attachments.
            policy: Optional pre-computed execution policy.
            context_assembler: Optional context assembler.
            executor: Optional async execution callback.
            mode: Production execution or non-authoritative shadow observation.

        Returns:
            Normalized result with production or shadow status fields.
        """

        mode = WorkflowMode(mode)
        normalized_run_id = str(run_id).strip() or f"run-{uuid.uuid4().hex}"
        trace_id = f"trace-{uuid.uuid4().hex}"
        watchdog = Watchdog(run_id=normalized_run_id)
        result = RunResult(run_id=normalized_run_id, trace_id=trace_id)
        context = WorkflowRunContext(
            run_id=normalized_run_id,
            trace_id=trace_id,
            runtime_instance_id="",
            mode=mode,
            watchdog=watchdog,
            result=result,
        )

        if not self.enabled:
            if mode is WorkflowMode.SHADOW:
                result.terminal_status = "SHADOW_FAILED"
                result.shadow_status = "SHADOW_FAILED"
            else:
                result.terminal_status = "DISABLED"
                result.final_status = "DISABLED"
            watchdog.finish(result.terminal_status)
            result.elapsed_ms = int(watchdog.model_total_s * 1000)
            return result

        if mode is WorkflowMode.PRODUCTION:
            try:
                runtime_metadata = self._evidence_store.build_runtime_metadata()
                context.runtime_instance_id = str(
                    runtime_metadata.get("runtime_instance_id", "")
                ).strip()
                context.run_identity = RunIdentity(
                    trace_id=context.trace_id,
                    run_id=context.run_id,
                    runtime_instance_id=context.runtime_instance_id,
                )
                context.owns_run = bool(
                    self._evidence_store.start_run(
                        trace_id=context.trace_id,
                        run_id=context.run_id,
                        runtime_instance_id=context.runtime_instance_id,
                        session_id=str(session_id),
                        principal_id=str(principal_id),
                        goal=message_text,
                        runtime_fingerprint=str(
                            runtime_metadata.get("runtime_fingerprint", "")
                        ),
                        git_commit=str(runtime_metadata.get("git_commit", "")),
                        workspace_hash=str(runtime_metadata.get("workspace_hash", "")),
                        config_hash=str(runtime_metadata.get("config_hash", "")),
                        plugin_catalog_hash=str(
                            runtime_metadata.get("plugin_catalog_hash", "")
                        ),
                        pid=int(runtime_metadata.get("pid", 0) or 0),
                        runtime_started_at=float(
                            runtime_metadata.get("runtime_started_at", 0) or 0
                        ),
                        route="workflow",
                    )
                )
            except Exception as exc:
                logger.error("Workflow run ownership failed: %s", exc, exc_info=True)
                result.terminal_status = "FAILED"
                result.final_status = "FAILED"
                result.error_code = RUN_OWNERSHIP_NOT_ACQUIRED
                watchdog.finish(result.final_status)
                result.elapsed_ms = int(watchdog.model_total_s * 1000)
                return result
            if not context.owns_run:
                result.terminal_status = "FAILED"
                result.final_status = "FAILED"
                result.error_code = RUN_OWNERSHIP_NOT_ACQUIRED
                watchdog.finish(result.final_status)
                result.elapsed_ms = int(watchdog.model_total_s * 1000)
                return result

        try:
            await self._phase_context(context, context_assembler)
            context.plan = await self._phase_semantic(
                context,
                message_text,
                has_image=has_image,
                has_audio=has_audio,
            )
            await self._phase_execution_plan(context)
            await self._phase_contract_gate(context)
            await self._phase_policy(context, policy)

            if mode is WorkflowMode.SHADOW:
                result.shadow_status = "SHADOW_PLANNED"
                if executor is not None:
                    outcome = await self._phase_execute(context, executor)
                    result.tool_outcome = outcome
                    await self._phase_validate(context, outcome)
                    await self._phase_evidence(context, outcome)
                    result.shadow_status = "SHADOW_OBSERVED"
                result.terminal_status = result.shadow_status
                watchdog.finish(result.shadow_status)
                result.elapsed_ms = int(watchdog.model_total_s * 1000)
                return result

            if executor is None:
                completion = self._check_completion(context)
                result.completion_status = completion.completion_status
                result.error_code = completion.error_code or EXECUTOR_NOT_CONFIGURED
                result.evidence_ids = list(completion.valid_evidence_ids)
                completion_written = self._evidence_store.write_completion(
                    context.trace_id,
                    completion.completion_status,
                    completion.completion_reason,
                )
                terminal_written = self._evidence_store.finish_run(
                    context.trace_id,
                    "FAILED",
                    reason=(
                        completion.completion_reason
                        if completion_written
                        else TERMINAL_WRITE_REJECTED
                    ),
                )
                result.terminal_status = "FAILED"
                result.final_status = "FAILED"
                if not completion_written or not terminal_written:
                    result.error_code = TERMINAL_WRITE_REJECTED
                watchdog.finish(result.final_status)
                result.elapsed_ms = int(watchdog.model_total_s * 1000)
                return result

            outcome = await self._phase_execute(context, executor)
            if not isinstance(outcome, ToolOutcome):
                outcome = ToolOutcome(
                    status="empty",
                    result_status="empty",
                    error_code="EMPTY_EXECUTION_RESULT",
                )
            result.tool_outcome = outcome
            result.evidence_ids = list(outcome.evidence_ids)
            signal = outcome.structured_content
            if isinstance(signal, dict) and bool(signal.get("background_submission")):
                context.background_submission = True
                job_id = str(signal.get("job_id", "") or "").strip()
                if job_id:
                    context.pending_background_job_ids = [job_id]
            await self._phase_validate(context, outcome)
            await self._phase_evidence(context, outcome)
            await self._phase_persona_guard(context)
            await self._phase_complete(context)

            completion = self._check_completion(context, outcome=outcome)
            final_status = {
                "SATISFIED": "COMPLETED",
                "PENDING_BACKGROUND": "PARTIAL",
            }.get(completion.completion_status, "FAILED")
            result.completion_status = completion.completion_status
            result.error_code = completion.error_code or outcome.error_code
            result.evidence_ids = list(completion.valid_evidence_ids)
            result.pending_job_ids = list(completion.pending_job_ids)
            completion_written = self._evidence_store.write_completion(
                context.trace_id,
                completion.completion_status,
                completion.completion_reason,
            )
            persisted_final_status = final_status if completion_written else "FAILED"
            terminal_written = self._evidence_store.finish_run(
                context.trace_id,
                persisted_final_status,
                reason=(
                    completion.completion_reason
                    if completion_written
                    else TERMINAL_WRITE_REJECTED
                ),
                final_response=outcome.content or outcome.structured_content,
            )
            if terminal_written and completion_written:
                result.terminal_status = final_status
                result.final_status = final_status
            else:
                result.terminal_status = "FAILED"
                result.final_status = "FAILED"
                result.completion_status = "UNSATISFIED"
                result.error_code = TERMINAL_WRITE_REJECTED
            watchdog.finish(result.final_status)
            result.elapsed_ms = int(watchdog.model_total_s * 1000)
            result.response_text = outcome.content
            return result

        except asyncio.CancelledError:
            watchdog.aborted = True
            if mode is WorkflowMode.SHADOW:
                result.shadow_status = "SHADOW_FAILED"
                result.terminal_status = result.shadow_status
                watchdog.finish(result.shadow_status)
            else:
                completion = self._check_completion(
                    context, hard_terminal_status="CANCELLED"
                )
                result.completion_status = completion.completion_status
                result.error_code = completion.error_code or "CANCELLED"
                completion_written = self._evidence_store.write_completion(
                    context.trace_id,
                    completion.completion_status,
                    completion.completion_reason,
                )
                cancelled = context.owns_run and self._evidence_store.cancel_run(
                    context.trace_id,
                    result.error_code,
                )
                result.terminal_status = "CANCELLED" if cancelled else "FAILED"
                result.final_status = result.terminal_status
                if not completion_written or not cancelled:
                    result.error_code = TERMINAL_WRITE_REJECTED
                watchdog.finish(result.final_status)
            result.elapsed_ms = int(watchdog.model_total_s * 1000)
            return result
        except TimeoutError:
            result.terminal_status = "SHADOW_FAILED"
            if mode is WorkflowMode.SHADOW:
                result.shadow_status = result.terminal_status
                watchdog.finish(result.shadow_status)
            else:
                completion = self._check_completion(
                    context, hard_terminal_status="TIMED_OUT"
                )
                result.completion_status = completion.completion_status
                result.error_code = completion.error_code or WORKFLOW_TIMED_OUT
                completion_written = self._evidence_store.write_completion(
                    context.trace_id,
                    completion.completion_status,
                    completion.completion_reason,
                )
                terminal_written = context.owns_run and self._evidence_store.finish_run(
                    context.trace_id,
                    "EXPIRED",
                    reason=(
                        completion.completion_reason
                        if completion_written
                        else TERMINAL_WRITE_REJECTED
                    ),
                )
                result.terminal_status = "EXPIRED" if terminal_written else "FAILED"
                result.final_status = result.terminal_status
                if not completion_written or not terminal_written:
                    result.error_code = TERMINAL_WRITE_REJECTED
                watchdog.finish(result.final_status)
            result.elapsed_ms = int(watchdog.model_total_s * 1000)
            return result
        except Exception as exc:
            logger.error("Workflow coordinator failed: %s", exc, exc_info=True)
            if mode is WorkflowMode.SHADOW:
                result.shadow_status = "SHADOW_FAILED"
                result.terminal_status = result.shadow_status
                watchdog.finish(result.shadow_status)
            else:
                completion = self._check_completion(
                    context, hard_terminal_status="FAILED"
                )
                result.completion_status = completion.completion_status
                result.error_code = completion.error_code or "COORDINATOR_ERROR"
                result.evidence_ids = list(completion.valid_evidence_ids)
                completion_written = self._evidence_store.write_completion(
                    context.trace_id,
                    completion.completion_status,
                    completion.completion_reason,
                )
                terminal_written = context.owns_run and self._evidence_store.finish_run(
                    context.trace_id,
                    "FAILED",
                    reason=(
                        completion.completion_reason
                        if completion_written
                        else TERMINAL_WRITE_REJECTED
                    ),
                )
                result.terminal_status = "FAILED"
                result.final_status = "FAILED"
                if not terminal_written:
                    result.error_code = TERMINAL_WRITE_REJECTED
                watchdog.finish(result.final_status)
            result.elapsed_ms = int(watchdog.model_total_s * 1000)
            return result

    def _check_completion(
        self,
        context: WorkflowRunContext,
        *,
        outcome: ToolOutcome | None = None,
        hard_terminal_status: str | None = None,
    ) -> CompletionCheckResult:
        """Evaluate an immutable snapshot for the current production Run.

        Args:
            context: Per-Run state containing the current Run identity and plan.
            outcome: Optional outcome used only for direct-send confirmation.
            hard_terminal_status: Lifecycle failure that cannot be upgraded.

        Returns:
            Shared pure completion-check result.
        """

        identity = context.run_identity
        if identity is None:
            return check_completion(
                CompletionCheckInput(
                    tool_required=bool(context.plan and context.plan.is_required()),
                    trace_id=context.trace_id,
                    run_id=context.run_id,
                    runtime_instance_id=context.runtime_instance_id,
                    attempts=(),
                    evidence=(),
                    hard_terminal_status=hard_terminal_status or "FAILED",
                    background_submission=context.background_submission,
                    pending_job_ids=tuple(context.pending_background_job_ids),
                )
            )
        attempts, evidence = snapshots_from_trace(
            self._evidence_store.get_trace(identity.trace_id)
        )
        # Gate 3A does not have a platform receipt with confirmed message IDs.
        # A local side-effect flag therefore cannot prove delivery completion.
        direct_send_confirmed = False
        return check_completion(
            CompletionCheckInput(
                tool_required=bool(context.plan and context.plan.is_required()),
                trace_id=identity.trace_id,
                run_id=identity.run_id,
                runtime_instance_id=identity.runtime_instance_id,
                attempts=attempts,
                evidence=evidence,
                hard_terminal_status=hard_terminal_status,
                background_submission=context.background_submission,
                pending_job_ids=tuple(context.pending_background_job_ids),
                direct_send_confirmed=direct_send_confirmed,
            )
        )

    def _update_phase(
        self,
        context: WorkflowRunContext,
        phase: RunPhase | str,
        **details: Any,
    ) -> bool:
        """Persist phase metadata only for a Run owned by this execution.

        Args:
            context: Per-Run workflow context carrying ownership state.
            phase: Lifecycle phase to persist.
            **details: Optional bounded phase metadata.

        Returns:
            Whether the production phase update was accepted.
        """

        if context.mode is not WorkflowMode.PRODUCTION or not context.owns_run:
            return False
        return bool(
            self._evidence_store.update_phase(
                context.trace_id,
                phase,
                **details,
            )
        )

    async def _phase_context(
        self,
        context: WorkflowRunContext,
        assembler: ContextAssembler | None,
    ) -> None:
        self._update_phase(context, RunPhase.CONTEXT_ASSEMBLING)
        if assembler is not None:
            items = assembler.assemble()
            self._update_phase(
                context,
                RunPhase.CONTEXT_ASSEMBLING,
                reason=f"assembled {len(items)} context items",
            )
        context.watchdog.touch()

    async def _phase_semantic(
        self,
        context: WorkflowRunContext,
        text: str,
        *,
        has_image: bool = False,
        has_audio: bool = False,
    ) -> ExecutionPlan:
        self._update_phase(context, RunPhase.SEMANTIC_PLANNING)
        state = infer_semantic_state(text, has_image=has_image, has_audio=has_audio)
        plan = ExecutionPlan(
            run_id=context.run_id,
            intent=state.intent,
            selected_tool=(
                state.preferred_capability_types[0]
                if state.preferred_capability_types
                else ""
            ),
            required_evidence=list(state.required_evidence),
            risk_level=state.risk_level,
            direct_execution_allowed=state.direct_execution_allowed,
        )
        if state.tool_required and plan.selected_tool:
            plan.fallback_tools = state.preferred_capability_types[1:]
        self._update_phase(
            context,
            RunPhase.SEMANTIC_PLANNING,
            plan=plan.to_dict(),
        )
        context.watchdog.touch()
        return plan

    async def _phase_execution_plan(self, context: WorkflowRunContext) -> None:
        plan = context.plan
        if plan is None:
            raise RuntimeError("Execution plan was not created")
        self._update_phase(
            context,
            RunPhase.EXECUTION_PLANNING,
            plan=plan.to_dict() if plan.is_required() else None,
        )
        context.watchdog.touch()

    async def _phase_policy(
        self,
        context: WorkflowRunContext,
        policy: Any,
    ) -> None:
        del policy
        self._update_phase(context, RunPhase.POLICY_CHECKING)
        context.watchdog.touch()

    async def _phase_execute(
        self,
        context: WorkflowRunContext,
        executor: Any,
    ) -> ToolOutcome | None:
        self._update_phase(context, RunPhase.EXECUTING)
        context.watchdog.touch()
        if executor is None:
            return None
        started = context.watchdog.record_tool_start()
        timeout_seconds = (
            float(context.plan.timeout_seconds) if context.plan is not None else 120.0
        )
        if timeout_seconds > 0:
            context.watchdog.deadline_at = time.monotonic() + timeout_seconds
        try:
            outcome = await asyncio.wait_for(executor(), timeout=timeout_seconds)
            context.result.executed = True
            context.result.plan_executed = True
            context.result.attempt_count += 1
            return outcome
        finally:
            context.watchdog.record_tool_end(started)

    async def _phase_validate(
        self,
        context: WorkflowRunContext,
        outcome: ToolOutcome | None,
    ) -> CompletionDecision:
        """Validate one execution result without claiming unsupported completion.

        Args:
            context: Per-Run workflow context containing the execution plan.
            outcome: Normalized executor outcome, if one was produced.

        Returns:
            Conservative completion decision for the current Run only.
        """

        self._update_phase(context, RunPhase.VALIDATING)
        plan = context.plan
        if outcome is None:
            decision = CompletionDecision(
                complete=False,
                status="empty",
                reason="executor produced no result",
                missing_evidence=list(plan.required_evidence if plan else []),
            )
        else:
            decision = AgentSupervisor.check(
                outcome,
                required_evidence=plan.required_evidence if plan else None,
                completion_check=plan.completion_check if plan else None,
            )
            if decision.complete and not any(
                str(evidence_id).strip() for evidence_id in outcome.evidence_ids
            ):
                decision = CompletionDecision(
                    complete=False,
                    status="unverified",
                    reason="execution produced no bound evidence",
                    missing_evidence=list(plan.required_evidence if plan else []),
                )
        self._update_phase(
            context,
            RunPhase.VALIDATING,
            reason=f"supervisor: {decision.status} complete={decision.complete}",
        )
        context.watchdog.touch()
        return decision

    async def _phase_evidence(
        self,
        context: WorkflowRunContext,
        outcome: ToolOutcome | None,
    ) -> None:
        del outcome
        self._update_phase(context, RunPhase.BUILDING_EVIDENCE)
        context.watchdog.touch()

    async def _phase_complete(self, context: WorkflowRunContext) -> None:
        self._update_phase(context, RunPhase.COMPLETING)
        context.watchdog.touch()

    async def _phase_contract_gate(self, context: WorkflowRunContext) -> None:
        """Validate the selected tool contract before execution.

        Args:
            context: Per-Run workflow context containing the execution plan.
        """

        plan = context.plan
        if plan is None or not plan.selected_tool:
            return
        try:
            descriptor = ToolGateway.describe_by_name(plan.selected_tool)
            active = getattr(descriptor, "active", "unknown")
            self._update_phase(
                context,
                "CONTRACT_CHECK",
                reason=f"contract gate: {plan.selected_tool} active={active}",
            )
        except Exception as exc:
            self._update_phase(
                context,
                "CONTRACT_CHECK",
                reason=f"contract gate failed: {exc}",
            )
        context.watchdog.touch()

    async def _phase_persona_guard(self, context: WorkflowRunContext) -> None:
        """Apply persona policy and claim guard.

        Args:
            context: Per-Run workflow context containing the response candidate.
        """

        self._update_phase(context, "PERSONA_GUARD")
        if context.result.response_text:
            validation = self._style.validate(
                context.result.response_text,
                self._persona,
            )
            self._update_phase(
                context,
                "PERSONA_GUARD" if validation.valid else "CLAIM_GUARD",
                reason=(
                    "style valid"
                    if validation.valid
                    else f"style issues: {validation.issues}"
                ),
            )
        context.watchdog.touch()

    async def consolidate_memory(
        self,
        *,
        subject_id: str,
        scope: str,
        content: str,
        memory_type: MemoryType = MemoryType.EPISODIC,
        source_event_ids: list[str] | None = None,
    ) -> str | None:
        """Queue a memory consolidation job (background-safe)."""
        try:
            entry = self._memory.add(
                subject_id=subject_id,
                scope=scope,
                memory_type=memory_type,
                content=content,
                source_event_ids=list(source_event_ids or []),
            )
            return entry.memory_id
        except Exception as exc:
            logger.warning("Memory consolidation failed: %s", exc)
            return None

    def match_recipe(self, intent: str) -> str | None:
        """Find a workflow recipe for the given intent."""
        recipe = self._recipes.match(intent)
        return recipe.recipe_id if recipe else None

    def record_event(
        self,
        *,
        group_id: str,
        message_id: str,
        sender_id: str,
        sender_name: str = "",
        content: str = "",
        content_type: str = "text",
        image_ids: list[str] | None = None,
    ) -> None:
        """Record a conversation event for downstream reference resolution."""
        event = ConversationEvent(
            group_id=group_id,
            message_id=message_id,
            sender_id=sender_id,
            sender_name=sender_name,
            content=content,
            content_type=content_type,
            image_ids=list(image_ids or []),
            timestamp=time.time(),
        )
        self._conversation.record(event)
