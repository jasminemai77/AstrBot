from __future__ import annotations

import ast
import asyncio
import sqlite3
from collections import defaultdict
from pathlib import Path
from typing import Any

import pytest

import astrbot.core.agent.workflow.coordinator as coordinator_module
from astrbot.core.agent.evidence_store import AgentEvidenceStore
from astrbot.core.agent.execution_plan import ExecutionPlan
from astrbot.core.agent.tool import ToolOutcome
from astrbot.core.agent.workflow.coordinator import (
    RUN_OWNERSHIP_NOT_ACQUIRED,
    TERMINAL_WRITE_REJECTED,
    AgentWorkflowCoordinator,
    RunPhase,
    WorkflowMode,
)


class FakeEvidenceStore:
    """Record lifecycle calls without opening an evidence database."""

    def __init__(self) -> None:
        self.events: list[tuple[str, str, str]] = []
        self.starts: list[dict[str, Any]] = []
        self.phases: dict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)
        self.completions: list[tuple[str, str, str]] = []
        self.finishes: list[tuple[str, str, str]] = []
        self.cancels: list[tuple[str, str]] = []
        self.sends: list[tuple[str, str, str]] = []
        self.replies: list[tuple[str, str]] = []
        self.start_result = True
        self.completion_result = True
        self.finish_result = True
        self.cancel_result = True
        self.runtime_instance_id = "runtime-test"
        self.traces: dict[str, dict[str, Any]] = {}
        self.identities_by_run_id: dict[str, dict[str, str]] = {}

    def build_runtime_metadata(self) -> dict[str, Any]:
        """Return complete deterministic runtime metadata."""

        return {
            "runtime_instance_id": self.runtime_instance_id,
            "runtime_fingerprint": "fingerprint",
            "git_commit": "commit",
            "workspace_hash": "workspace",
            "config_hash": "config",
            "plugin_catalog_hash": "plugins",
            "pid": 123,
            "runtime_started_at": 456.0,
        }

    def start_run(self, **kwargs: Any) -> bool:
        """Record an ownership request and return the configured result."""

        self.starts.append(dict(kwargs))
        self.events.append(("start_run", kwargs["trace_id"], kwargs["run_id"]))
        if self.start_result:
            identity = {
                "trace_id": str(kwargs["trace_id"]),
                "run_id": str(kwargs["run_id"]),
                "runtime_instance_id": str(kwargs["runtime_instance_id"]),
            }
            self.identities_by_run_id[identity["run_id"]] = identity
            self.traces[identity["trace_id"]] = {
                "run": dict(identity),
                "attempts": [],
                "evidence": [],
            }
        return self.start_result

    def get_trace(self, trace_id: str) -> dict[str, Any] | None:
        """Return an immutable-style snapshot for the requested test Run."""

        trace = self.traces.get(trace_id)
        if trace is None:
            return None
        return {
            "run": dict(trace["run"]),
            "attempts": [dict(item) for item in trace["attempts"]],
            "evidence": [dict(item) for item in trace["evidence"]],
        }

    def start_attempt(
        self,
        *,
        trace_id: str,
        run_id: str,
        runtime_instance_id: str,
        tool_name: str,
        **kwargs: Any,
    ) -> str:
        """Create one test Attempt bound to an owned Run."""

        del kwargs
        attempt_id = f"attempt-{run_id}-{len(self.traces[trace_id]['attempts']) + 1}"
        self.traces[trace_id]["attempts"].append(
            {
                "attempt_id": attempt_id,
                "trace_id": trace_id,
                "run_id": run_id,
                "runtime_instance_id": runtime_instance_id,
                "tool_name": tool_name,
                "execution_status": "",
                "result_status": "unknown",
                "result_valid": 0,
            }
        )
        return attempt_id

    def finish_attempt(
        self,
        *,
        attempt_id: str,
        execution_status: str,
        result_status: str,
        result_valid: bool,
        **kwargs: Any,
    ) -> bool:
        """Finalize one test Attempt."""

        del kwargs
        for trace in self.traces.values():
            for attempt in trace["attempts"]:
                if attempt["attempt_id"] == attempt_id:
                    attempt.update(
                        execution_status=execution_status,
                        result_status=result_status,
                        result_valid=int(result_valid),
                    )
                    return True
        return False

    def record_evidence(
        self,
        *,
        trace_id: str,
        attempt_id: str,
        source_name: str,
        content: Any,
        freshness: str = "live",
        confidence: float = 1.0,
        **kwargs: Any,
    ) -> str:
        """Record one matching test Evidence row."""

        del kwargs
        evidence_id = f"evidence-{attempt_id}"
        self.traces[trace_id]["evidence"].append(
            {
                "evidence_id": evidence_id,
                "attempt_id": attempt_id,
                "trace_id": trace_id,
                "source_name": source_name,
                "content_hash": f"hash-{content}",
                "freshness": freshness,
                "confidence": confidence,
            }
        )
        return evidence_id

    def update_phase(self, trace_id: str, phase: str, **kwargs: Any) -> bool:
        """Record a production phase update."""

        self.phases[trace_id].append((str(phase), kwargs))
        self.events.append(("update_phase", trace_id, str(phase)))
        return True

    def write_completion(self, trace_id: str, status: str, reason: str = "") -> bool:
        """Record completion metadata."""

        self.completions.append((trace_id, status, reason))
        self.events.append(("write_completion", trace_id, status))
        return self.completion_result

    def finish_run(
        self,
        trace_id: str,
        status: str,
        *,
        reason: str = "",
        final_response: Any | None = None,
    ) -> bool:
        """Record a terminal finish request."""

        del final_response
        self.finishes.append((trace_id, status, reason))
        self.events.append(("finish_run", trace_id, status))
        return self.finish_result

    def cancel_run(self, trace_id: str, reason: str = "") -> bool:
        """Record a terminal cancellation request."""

        self.cancels.append((trace_id, reason))
        self.events.append(("cancel_run", trace_id, reason))
        return self.cancel_result

    def write_send(self, trace_id: str, status: str, message_ids: str = "") -> bool:
        """Record an unexpected send call."""

        self.sends.append((trace_id, status, message_ids))
        return True

    def write_reply(self, trace_id: str, text: str) -> bool:
        """Record an unexpected reply call."""

        self.replies.append((trace_id, text))
        return True


def _valid_outcome(content: str = "verified") -> ToolOutcome:
    """Build an explicitly valid outcome with bound evidence."""

    return ToolOutcome(
        status="success",
        result_valid=True,
        result_status="valid",
        content=content,
        evidence_ids=[f"evidence-{content}"],
    )


def _set_required_plan(
    coordinator: AgentWorkflowCoordinator,
    *,
    timeout_seconds: float = 120.0,
    required_evidence: list[str] | None = None,
) -> None:
    """Install a deterministic required plan on one test coordinator.

    Args:
        coordinator: Coordinator instance to configure.
        timeout_seconds: Executor timeout for the generated plan.
        required_evidence: Optional required evidence identifiers.
    """

    async def phase_semantic(context, text, *, has_image=False, has_audio=False):
        del text, has_image, has_audio
        return ExecutionPlan(
            run_id=context.run_id,
            selected_tool="test_tool",
            required_evidence=list(required_evidence or []),
            timeout_seconds=timeout_seconds,
        )

    coordinator._phase_semantic = phase_semantic
    if getattr(coordinator, "_gate3_snapshot_recorder_installed", False):
        return

    original_phase_execute = coordinator._phase_execute

    async def phase_execute(context, executor):
        outcome = await original_phase_execute(context, executor)
        if (
            context.mode is WorkflowMode.PRODUCTION
            and context.run_identity is not None
            and isinstance(outcome, ToolOutcome)
        ):
            identity = context.run_identity
            attempt_id = coordinator._evidence_store.start_attempt(
                trace_id=identity.trace_id,
                run_id=identity.run_id,
                runtime_instance_id=identity.runtime_instance_id,
                tool_name="test_tool",
            )
            evidence_ids: list[str] = []
            if outcome.result_valid and outcome.result_status == "valid":
                evidence_ids.append(
                    coordinator._evidence_store.record_evidence(
                        trace_id=identity.trace_id,
                        attempt_id=attempt_id,
                        source_name="test_tool",
                        content=outcome.content
                        or outcome.structured_content
                        or "verified",
                        freshness="live",
                        confidence=1.0,
                    )
                )
            coordinator._evidence_store.finish_attempt(
                attempt_id=attempt_id,
                execution_status=outcome.status,
                result_status=outcome.result_status,
                result_valid=outcome.result_valid,
                delivery_status=outcome.delivery_status,
                error_code=outcome.error_code,
                output=outcome.content or outcome.structured_content,
            )
            outcome.trace_id = identity.trace_id
            outcome.attempt_id = attempt_id
            outcome.evidence_ids = evidence_ids
        return outcome

    coordinator._phase_execute = phase_execute
    coordinator._gate3_snapshot_recorder_installed = True


@pytest.fixture
def make_coordinator(monkeypatch):
    """Build coordinators whose tests cannot touch production databases."""

    monkeypatch.setattr(coordinator_module, "ConversationEventStore", lambda: object())
    monkeypatch.setattr(coordinator_module, "LayeredMemoryStore", lambda: object())

    def factory(*, enabled: bool = True, evidence: FakeEvidenceStore | None = None):
        store = evidence or FakeEvidenceStore()
        return AgentWorkflowCoordinator(enabled=enabled, evidence_store=store), store

    return factory


def _sqlite_coordinator(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> tuple[AgentWorkflowCoordinator, AgentEvidenceStore]:
    """Build a coordinator backed by a real temporary SQLite store."""

    monkeypatch.setattr(coordinator_module, "ConversationEventStore", lambda: object())
    monkeypatch.setattr(coordinator_module, "LayeredMemoryStore", lambda: object())
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    return AgentWorkflowCoordinator(enabled=True, evidence_store=store), store


@pytest.mark.asyncio
async def test_workflow_mode_omission_raises_type_error(make_coordinator):
    coord, _ = make_coordinator()
    with pytest.raises(TypeError):
        await coord.execute()


def test_internal_pipeline_passes_explicit_shadow_mode() -> None:
    source_path = (
        Path(__file__).parents[2]
        / "astrbot/core/pipeline/process_stage/method/agent_sub_stages/internal.py"
    )
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "execute"
        and any(
            isinstance(keyword.value, ast.Attribute)
            and isinstance(keyword.value.value, ast.Name)
            and keyword.arg == "mode"
            and keyword.value.value.id == "WorkflowMode"
            and keyword.value.attr == "SHADOW"
            for keyword in node.keywords
        )
    ]
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_shadow_does_not_start_run(make_coordinator):
    coord, evidence = make_coordinator()
    result = await coord.execute(message_text="observe", mode=WorkflowMode.SHADOW)
    assert result.terminal_status == "SHADOW_PLANNED"
    assert evidence.starts == []


@pytest.mark.asyncio
async def test_shadow_does_not_write_completion(make_coordinator):
    coord, evidence = make_coordinator()
    await coord.execute(message_text="observe", mode=WorkflowMode.SHADOW)
    assert evidence.completions == []


@pytest.mark.asyncio
async def test_shadow_does_not_finish_or_cancel(make_coordinator):
    coord, evidence = make_coordinator()
    await coord.execute(message_text="observe", mode=WorkflowMode.SHADOW)
    assert evidence.finishes == []
    assert evidence.cancels == []
    assert evidence.phases == {}


@pytest.mark.asyncio
async def test_shadow_never_returns_production_completed(make_coordinator):
    coord, _ = make_coordinator()

    async def executor():
        return _valid_outcome()

    result = await coord.execute(executor=executor, mode=WorkflowMode.SHADOW)
    assert result.terminal_status == "SHADOW_OBSERVED"
    assert result.final_status == ""
    assert result.completion_status == ""


@pytest.mark.asyncio
async def test_production_starts_run_before_other_writers(make_coordinator):
    coord, evidence = make_coordinator()
    _set_required_plan(coord)
    await coord.execute(
        run_id="run-order",
        executor=lambda: _async_value(_valid_outcome()),
        mode=WorkflowMode.PRODUCTION,
    )
    assert evidence.events[0][0] == "start_run"
    first_completion = next(
        i for i, event in enumerate(evidence.events) if event[0] == "write_completion"
    )
    first_finish = next(
        i for i, event in enumerate(evidence.events) if event[0] == "finish_run"
    )
    assert first_completion < first_finish


async def _async_value(value: Any) -> Any:
    """Return one value through an async callable."""

    return value


@pytest.mark.asyncio
async def test_production_owns_only_started_run(make_coordinator):
    coord, evidence = make_coordinator()
    _set_required_plan(coord)
    result = await coord.execute(
        run_id="owned",
        executor=lambda: _async_value(_valid_outcome()),
        mode=WorkflowMode.PRODUCTION,
    )
    assert result.final_status == "COMPLETED"
    assert len(evidence.starts) == 1
    assert evidence.finishes[0][0] == evidence.starts[0]["trace_id"]


@pytest.mark.asyncio
async def test_start_run_failure_prevents_terminal_writes(make_coordinator):
    evidence = FakeEvidenceStore()
    evidence.start_result = False
    coord, _ = make_coordinator(evidence=evidence)
    result = await coord.execute(
        run_id="not-owned",
        executor=lambda: _async_value(_valid_outcome()),
        mode=WorkflowMode.PRODUCTION,
    )
    assert result.error_code == RUN_OWNERSHIP_NOT_ACQUIRED
    assert evidence.completions == []
    assert evidence.finishes == []
    assert evidence.cancels == []


@pytest.mark.asyncio
async def test_required_plan_without_executor_fails(make_coordinator):
    coord, evidence = make_coordinator()
    _set_required_plan(coord)
    result = await coord.execute(
        run_id="missing-executor", mode=WorkflowMode.PRODUCTION
    )
    assert result.final_status == "FAILED"
    assert result.terminal_status == "FAILED"
    assert result.error_code == "PLAN_NOT_EXECUTED"
    assert evidence.finishes[-1][1] == "FAILED"


@pytest.mark.asyncio
async def test_required_plan_without_executor_is_unsatisfied(make_coordinator):
    coord, evidence = make_coordinator()
    _set_required_plan(coord)
    result = await coord.execute(
        run_id="missing-executor", mode=WorkflowMode.PRODUCTION
    )
    assert result.completion_status == "UNSATISFIED"
    assert evidence.completions[-1][1:] == ("UNSATISFIED", "PLAN_NOT_EXECUTED")


@pytest.mark.asyncio
async def test_required_plan_without_executor_creates_no_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    coord, store = _sqlite_coordinator(monkeypatch, tmp_path)
    _set_required_plan(coord)
    await coord.execute(run_id="missing-executor", mode=WorkflowMode.PRODUCTION)
    with sqlite3.connect(store.database_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM tool_attempts").fetchone()[0] == 0


@pytest.mark.asyncio
async def test_successful_execution_writes_completion_before_finish(make_coordinator):
    coord, evidence = make_coordinator()
    _set_required_plan(coord)
    result = await coord.execute(
        run_id="success",
        executor=lambda: _async_value(_valid_outcome()),
        mode=WorkflowMode.PRODUCTION,
    )
    names = [event[0] for event in evidence.events]
    assert result.final_status == "COMPLETED"
    assert names.index("write_completion") < names.index("finish_run")


@pytest.mark.asyncio
async def test_background_submission_is_pending_and_partial(make_coordinator):
    coord, evidence = make_coordinator()
    _set_required_plan(coord)
    outcome = _valid_outcome("submitted")
    outcome.structured_content = {
        "kind": "background_job_submission",
        "background_submission": True,
        "job_id": "job-current",
        "job_status": "queued",
    }

    result = await coord.execute(
        run_id="background-submission",
        executor=lambda: _async_value(outcome),
        mode=WorkflowMode.PRODUCTION,
    )

    assert result.completion_status == "PENDING_BACKGROUND"
    assert result.final_status == "PARTIAL"
    assert result.terminal_status == "PARTIAL"
    assert result.pending_job_ids == ["job-current"]
    assert evidence.completions[-1][1:] == (
        "PENDING_BACKGROUND",
        "BACKGROUND_JOB_SUBMITTED",
    )
    assert evidence.finishes[-1][1] == "PARTIAL"
    assert len(evidence.starts) == 1
    assert sum(len(trace["attempts"]) for trace in evidence.traces.values()) == 1


@pytest.mark.asyncio
async def test_background_like_text_without_structured_signal_is_not_pending(
    make_coordinator,
):
    coord, _ = make_coordinator()
    _set_required_plan(coord)
    outcome = _valid_outcome("Background task submitted. job_id=fake-text-only.")

    result = await coord.execute(
        run_id="background-text-only",
        executor=lambda: _async_value(outcome),
        mode=WorkflowMode.PRODUCTION,
    )

    assert result.completion_status == "SATISFIED"
    assert result.pending_job_ids == []


@pytest.mark.asyncio
async def test_direct_sent_without_receipt_is_unsatisfied(make_coordinator):
    coord, _ = make_coordinator()
    _set_required_plan(coord)
    outcome = _valid_outcome("sent locally")
    outcome.status = "direct_sent"
    outcome.side_effect_performed = True
    outcome.delivery_status = "CONFIRMED"

    result = await coord.execute(
        run_id="direct-sent-unconfirmed",
        executor=lambda: _async_value(outcome),
        mode=WorkflowMode.PRODUCTION,
    )

    assert result.completion_status == "UNSATISFIED"
    assert result.final_status == "FAILED"
    assert result.error_code == "DIRECT_SEND_UNCONFIRMED"


@pytest.mark.asyncio
async def test_failed_execution_never_satisfied(make_coordinator):
    coord, evidence = make_coordinator()
    _set_required_plan(coord)
    failed = ToolOutcome(status="failed", result_status="invalid", error_code="BROKEN")
    result = await coord.execute(
        run_id="failed",
        executor=lambda: _async_value(failed),
        mode=WorkflowMode.PRODUCTION,
    )
    assert result.final_status == "FAILED"
    assert result.completion_status == "UNSATISFIED"
    assert all(status != "SATISFIED" for _, status, _ in evidence.completions)


@pytest.mark.asyncio
async def test_empty_result_never_completed(make_coordinator):
    coord, _ = make_coordinator()
    _set_required_plan(coord)
    result = await coord.execute(
        run_id="empty",
        executor=lambda: _async_value(None),
        mode=WorkflowMode.PRODUCTION,
    )
    assert result.final_status == "FAILED"
    assert result.completion_status == "UNSATISFIED"


@pytest.mark.asyncio
async def test_cancellation_calls_cancel_once(make_coordinator):
    coord, evidence = make_coordinator()
    _set_required_plan(coord)

    async def executor():
        raise asyncio.CancelledError

    result = await coord.execute(
        run_id="cancelled", executor=executor, mode=WorkflowMode.PRODUCTION
    )
    assert result.final_status == "CANCELLED"
    assert len(evidence.cancels) == 1


@pytest.mark.asyncio
async def test_cancellation_does_not_call_finish(make_coordinator):
    coord, evidence = make_coordinator()
    _set_required_plan(coord)

    async def executor():
        raise asyncio.CancelledError

    await coord.execute(
        run_id="cancelled", executor=executor, mode=WorkflowMode.PRODUCTION
    )
    assert evidence.finishes == []


@pytest.mark.asyncio
async def test_timeout_writes_one_terminal_state(make_coordinator):
    coord, evidence = make_coordinator()
    _set_required_plan(coord, timeout_seconds=0.01)

    async def executor():
        await asyncio.sleep(1)
        return _valid_outcome()

    result = await coord.execute(
        run_id="timeout", executor=executor, mode=WorkflowMode.PRODUCTION
    )
    assert result.final_status == "EXPIRED"
    assert result.error_code == "TIMED_OUT"
    assert len(evidence.finishes) == 1
    assert evidence.cancels == []
    assert evidence.completions[-1][1:] == (
        "UNSATISFIED",
        "HARD_TERMINAL_TIMED_OUT",
    )
    names = [event[0] for event in evidence.events]
    assert names.index("write_completion") < names.index("finish_run")


@pytest.mark.asyncio
async def test_exception_writes_one_terminal_state(make_coordinator):
    coord, evidence = make_coordinator()
    _set_required_plan(coord)

    async def executor():
        raise RuntimeError("boom")

    result = await coord.execute(
        run_id="exception", executor=executor, mode=WorkflowMode.PRODUCTION
    )
    assert result.final_status == "FAILED"
    assert result.completion_status == "UNSATISFIED"
    assert len(evidence.finishes) == 1
    assert evidence.cancels == []


@pytest.mark.asyncio
async def test_completion_failure_is_not_reported_as_completed(make_coordinator):
    evidence = FakeEvidenceStore()
    evidence.completion_result = False
    coord, _ = make_coordinator(evidence=evidence)
    _set_required_plan(coord)
    result = await coord.execute(
        run_id="completion-lost",
        executor=lambda: _async_value(_valid_outcome()),
        mode=WorkflowMode.PRODUCTION,
    )
    assert result.terminal_status == "FAILED"
    assert result.final_status == "FAILED"
    assert result.completion_status == "UNSATISFIED"
    assert result.error_code == TERMINAL_WRITE_REJECTED
    assert evidence.finishes == [(result.trace_id, "FAILED", TERMINAL_WRITE_REJECTED)]


@pytest.mark.asyncio
async def test_finish_failure_is_not_reported_as_completed(make_coordinator):
    evidence = FakeEvidenceStore()
    evidence.finish_result = False
    coord, _ = make_coordinator(evidence=evidence)
    _set_required_plan(coord)
    result = await coord.execute(
        run_id="finish-lost",
        executor=lambda: _async_value(_valid_outcome()),
        mode=WorkflowMode.PRODUCTION,
    )
    assert result.terminal_status == "FAILED"
    assert result.final_status == "FAILED"
    assert result.completion_status == "UNSATISFIED"
    assert result.error_code == TERMINAL_WRITE_REJECTED


@pytest.mark.asyncio
async def test_no_writer_runs_after_terminal_finish(make_coordinator):
    coord, evidence = make_coordinator()
    _set_required_plan(coord)
    await coord.execute(
        run_id="terminal-order",
        executor=lambda: _async_value(_valid_outcome()),
        mode=WorkflowMode.PRODUCTION,
    )
    terminal_index = next(
        i for i, event in enumerate(evidence.events) if event[0] == "finish_run"
    )
    assert all(
        event[0] not in {"update_phase", "write_completion", "cancel_run"}
        for event in evidence.events[terminal_index + 1 :]
    )


@pytest.mark.asyncio
async def test_concurrent_runs_isolate_identity_watchdog_plan_and_result(
    make_coordinator,
):
    coord, evidence = make_coordinator()
    observed: dict[str, tuple[str, str, int, int, int]] = {}

    async def semantic(context, text, *, has_image=False, has_audio=False):
        del text, has_image, has_audio
        plan = ExecutionPlan(
            run_id=context.run_id, selected_tool=f"tool-{context.run_id}"
        )
        observed[context.run_id] = (
            context.trace_id,
            context.runtime_instance_id,
            id(context.watchdog),
            id(plan),
            id(context.result),
        )
        return plan

    coord._phase_semantic = semantic

    async def executor():
        await asyncio.sleep(0)
        return _valid_outcome()

    first, second = await asyncio.gather(
        coord.execute(run_id="run-a", executor=executor, mode=WorkflowMode.PRODUCTION),
        coord.execute(run_id="run-b", executor=executor, mode=WorkflowMode.PRODUCTION),
    )
    assert first.run_id != second.run_id
    assert first.trace_id != second.trace_id
    assert observed["run-a"][0] != observed["run-b"][0]
    assert observed["run-a"][2] != observed["run-b"][2]
    assert observed["run-a"][3] != observed["run-b"][3]
    assert observed["run-a"][4] != observed["run-b"][4]
    assert {item["run_id"] for item in evidence.starts} == {"run-a", "run-b"}
    assert {trace_id for trace_id, _, _ in evidence.completions} == {
        first.trace_id,
        second.trace_id,
    }
    assert {trace_id for trace_id, _, _ in evidence.finishes} == {
        first.trace_id,
        second.trace_id,
    }


@pytest.mark.asyncio
async def test_one_run_cancel_does_not_affect_other(make_coordinator):
    coord, evidence = make_coordinator()
    _set_required_plan(coord)
    release = asyncio.Event()

    async def cancelled_executor():
        await release.wait()
        raise asyncio.CancelledError

    async def successful_executor():
        release.set()
        return _valid_outcome("other")

    cancelled, completed = await asyncio.gather(
        coord.execute(
            run_id="cancel-one",
            executor=cancelled_executor,
            mode=WorkflowMode.PRODUCTION,
        ),
        coord.execute(
            run_id="complete-other",
            executor=successful_executor,
            mode=WorkflowMode.PRODUCTION,
        ),
    )
    assert cancelled.final_status == "CANCELLED"
    assert completed.final_status == "COMPLETED"
    assert evidence.cancels[0][0] != evidence.finishes[0][0]


@pytest.mark.asyncio
async def test_one_run_timeout_does_not_affect_other(make_coordinator):
    coord, evidence = make_coordinator()
    _set_required_plan(coord, timeout_seconds=0.01)

    async def timed_out_executor():
        await asyncio.sleep(1)
        return _valid_outcome("late")

    async def successful_executor():
        return _valid_outcome("on-time")

    timed_out, completed = await asyncio.gather(
        coord.execute(
            run_id="timeout-one",
            executor=timed_out_executor,
            mode=WorkflowMode.PRODUCTION,
        ),
        coord.execute(
            run_id="complete-other",
            executor=successful_executor,
            mode=WorkflowMode.PRODUCTION,
        ),
    )
    assert timed_out.final_status == "EXPIRED"
    assert timed_out.error_code == "TIMED_OUT"
    assert completed.final_status == "COMPLETED"
    assert {trace_id for trace_id, _, _ in evidence.finishes} == {
        timed_out.trace_id,
        completed.trace_id,
    }
    assert evidence.cancels == []


@pytest.mark.asyncio
async def test_shadow_and_production_concurrency_isolated(make_coordinator):
    coord, evidence = make_coordinator()
    _set_required_plan(coord)

    async def executor():
        await asyncio.sleep(0)
        return _valid_outcome()

    shadow, production = await asyncio.gather(
        coord.execute(run_id="shadow", executor=executor, mode=WorkflowMode.SHADOW),
        coord.execute(
            run_id="production", executor=executor, mode=WorkflowMode.PRODUCTION
        ),
    )
    assert shadow.terminal_status == "SHADOW_OBSERVED"
    assert production.final_status == "COMPLETED"
    assert len(evidence.starts) == 1
    assert evidence.starts[0]["run_id"] == "production"
    assert set(evidence.phases) == {production.trace_id}


@pytest.mark.asyncio
async def test_coordinator_never_calls_write_send(make_coordinator):
    coord, evidence = make_coordinator()
    _set_required_plan(coord)
    await coord.execute(
        executor=lambda: _async_value(_valid_outcome()), mode=WorkflowMode.PRODUCTION
    )
    assert evidence.sends == []


@pytest.mark.asyncio
async def test_coordinator_never_calls_write_reply(make_coordinator):
    coord, evidence = make_coordinator()
    _set_required_plan(coord)
    await coord.execute(
        executor=lambda: _async_value(_valid_outcome()), mode=WorkflowMode.PRODUCTION
    )
    assert evidence.replies == []


@pytest.mark.asyncio
async def test_real_sqlite_run_has_complete_three_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    coord, store = _sqlite_coordinator(monkeypatch, tmp_path)
    _set_required_plan(coord)
    result = await coord.execute(
        run_id="sqlite-identity",
        executor=lambda: _async_value(_valid_outcome()),
        mode=WorkflowMode.PRODUCTION,
    )
    with sqlite3.connect(store.database_path) as conn:
        row = conn.execute(
            "SELECT trace_id, run_id, runtime_instance_id FROM agent_runs WHERE trace_id=?",
            (result.trace_id,),
        ).fetchone()
    assert row is not None
    assert all(str(value).strip() for value in row)
    assert row[1] == result.run_id


@pytest.mark.asyncio
async def test_real_sqlite_production_run_has_one_terminal_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    coord, store = _sqlite_coordinator(monkeypatch, tmp_path)
    _set_required_plan(coord)
    result = await coord.execute(
        run_id="sqlite-terminal",
        executor=lambda: _async_value(_valid_outcome()),
        mode=WorkflowMode.PRODUCTION,
    )
    with sqlite3.connect(store.database_path) as conn:
        row = conn.execute(
            "SELECT status, final_status, completion_status, finished_at FROM agent_runs WHERE trace_id=?",
            (result.trace_id,),
        ).fetchone()
    assert row == ("finished", "COMPLETED", "SATISFIED", row[3])
    assert row[3] is not None


@pytest.mark.asyncio
async def test_real_sqlite_shadow_creates_no_agent_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    coord, store = _sqlite_coordinator(monkeypatch, tmp_path)
    result = await coord.execute(run_id="sqlite-shadow", mode=WorkflowMode.SHADOW)
    with sqlite3.connect(store.database_path) as conn:
        count = conn.execute("SELECT COUNT(*) FROM agent_runs").fetchone()[0]
    assert result.terminal_status == "SHADOW_PLANNED"
    assert count == 0


@pytest.mark.asyncio
async def test_real_sqlite_gate2b2_consistency_queries_are_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    coord, store = _sqlite_coordinator(monkeypatch, tmp_path)
    _set_required_plan(coord)
    completed = await coord.execute(
        run_id="sqlite-completed",
        executor=lambda: _async_value(_valid_outcome()),
        mode=WorkflowMode.PRODUCTION,
    )
    missing = await coord.execute(run_id="sqlite-missing", mode=WorkflowMode.PRODUCTION)
    shadow = await coord.execute(run_id="sqlite-shadow", mode=WorkflowMode.SHADOW)
    assert completed.final_status == "COMPLETED"
    assert missing.final_status == "FAILED"
    assert shadow.terminal_status == "SHADOW_PLANNED"

    with sqlite3.connect(store.database_path) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        checks = {
            "incomplete_agent_run_identity": conn.execute(
                """
                SELECT COUNT(*) FROM agent_runs
                WHERE TRIM(trace_id)='' OR TRIM(run_id)=''
                   OR TRIM(runtime_instance_id)=''
                """
            ).fetchone()[0],
            "duplicate_run_id": conn.execute(
                """
                SELECT COUNT(*) FROM (
                    SELECT run_id FROM agent_runs GROUP BY run_id HAVING COUNT(*) > 1
                )
                """
            ).fetchone()[0],
            "production_nonterminal_after_return": conn.execute(
                """
                SELECT COUNT(*) FROM agent_runs
                WHERE route='workflow'
                  AND (status <> 'finished' OR TRIM(final_status)='')
                """
            ).fetchone()[0],
            "shadow_agent_runs": conn.execute(
                "SELECT COUNT(*) FROM agent_runs WHERE run_id='sqlite-shadow'"
            ).fetchone()[0],
            "multiple_terminal_writes": conn.execute(
                """
                SELECT COUNT(*) FROM agent_runs
                WHERE status='finished'
                  AND (finished_at IS NULL OR TRIM(final_status)='')
                """
            ).fetchone()[0],
            "satisfied_failed_runs": conn.execute(
                """
                SELECT COUNT(*) FROM agent_runs
                WHERE completion_status='SATISFIED' AND final_status <> 'COMPLETED'
                """
            ).fetchone()[0],
            "executor_missing_completed_runs": conn.execute(
                """
                SELECT COUNT(*) FROM agent_runs
                WHERE completion_reason='EXECUTOR_NOT_CONFIGURED'
                  AND final_status='COMPLETED'
                """
            ).fetchone()[0],
        }
        foreign_key_violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    assert checks == dict.fromkeys(checks, 0)
    assert foreign_key_violations == []


def test_run_phase_enum():
    assert RunPhase.RECEIVED == "RECEIVED"
    assert RunPhase.TERMINAL == "TERMINAL"
