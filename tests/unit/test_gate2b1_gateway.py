from __future__ import annotations

import asyncio
import inspect
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from astrbot.core.agent.evidence_store import AgentEvidenceStore
from astrbot.core.agent.job_manager import AgentJobManager
from astrbot.core.agent.run_context import ContextWrapper
from astrbot.core.agent.tool import FunctionTool, ToolOutcome
from astrbot.core.agent.tool_gateway import RunIdentity, ToolGateway
from astrbot.core.astr_agent_tool_exec import FunctionToolExecutor


class _Event:
    def __init__(self, session_id: str = "private:gate2b1") -> None:
        self.unified_msg_origin = session_id
        self.message_str = "gate 2b1 test"
        self.extras: dict[str, object] = {}
        self._send_oper_count = 0
        self._result = None
        self.sent_messages: list[str] = []

    async def send(self, message) -> None:
        self.sent_messages.append(str(message))

    def get_extra(self, key: str, default=None):
        return self.extras.get(key, default)

    def set_extra(self, key: str, value) -> None:
        self.extras[key] = value

    def get_sender_id(self) -> str:
        return "gate2b1-user"

    def get_result(self):
        return self._result

    def set_result(self, result) -> None:
        self._result = result


async def _collect(stream) -> list[ToolOutcome]:
    return [item async for item in stream]


def _context(session_id: str = "private:gate2b1", *, timeout: int = 120):
    return ContextWrapper(
        context=SimpleNamespace(event=_Event(session_id)),
        tool_call_timeout=timeout,
    )


def _tool(name: str = "gate2b1_tool", *, active: bool = True) -> FunctionTool:
    return FunctionTool(
        name=name,
        description="Gate 2B1 lifecycle test tool.",
        parameters={
            "type": "object",
            "properties": {"value": {"type": "string"}},
            "additionalProperties": False,
        },
        active=active,
        read_only=True,
        idempotent=True,
        resource_group="plugin",
    )


def _start_parent(store: AgentEvidenceStore, suffix: str) -> RunIdentity:
    identity = RunIdentity(
        trace_id=f"trace-{suffix}",
        run_id=f"run-{suffix}",
        runtime_instance_id=f"runtime-{suffix}",
    )
    assert store.start_run(
        trace_id=identity.trace_id,
        run_id=identity.run_id,
        runtime_instance_id=identity.runtime_instance_id,
        session_id=f"private:{suffix}",
        principal_id="gate2b1-user",
        goal="gate 2b1 test",
        route="standard",
        is_test=True,
    )
    return identity


def _rows(store: AgentEvidenceStore, query: str):
    with sqlite3.connect(store.database_path) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute(query).fetchall()]


async def _wait_for_job(manager: AgentJobManager, job_id: str, timeout: float = 7.0):
    async with asyncio.timeout(timeout):
        while True:
            job = manager.get(job_id)
            if job and job.status in manager.TERMINAL_STATUSES:
                return job
            await asyncio.sleep(0.01)


def _job_id_from_outcome(outcome: ToolOutcome) -> str:
    assert isinstance(outcome.structured_content, dict)
    assert outcome.structured_content["background_submission"] is True
    job_id = str(outcome.structured_content["job_id"]).strip()
    assert job_id
    return job_id


@pytest.mark.asyncio
async def test_single_tool_call_creates_one_attempt_with_complete_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    identity = _start_parent(store, "single")
    monkeypatch.setattr(
        "astrbot.core.agent.tool_gateway.get_agent_evidence_store", lambda: store
    )

    async def executor(tool, run_context, **arguments):
        del tool, run_context, arguments
        yield "verified result"

    outcomes = await _collect(
        ToolGateway.invoke(
            executor,
            _tool("single_attempt_tool"),
            _context(),
            run_identity=identity,
            value="one",
        )
    )

    attempts = _rows(store, "SELECT * FROM tool_attempts")
    assert len(outcomes) == 1
    assert len(attempts) == 1
    assert attempts[0]["trace_id"] == identity.trace_id
    assert attempts[0]["run_id"] == identity.run_id
    assert attempts[0]["runtime_instance_id"] == identity.runtime_instance_id
    assert attempts[0]["status"] == "completed"
    assert attempts[0]["execution_status"] == "success"
    assert attempts[0]["finished_at"] is not None


@pytest.mark.asyncio
async def test_gateway_uses_parent_identity_and_does_not_finish_external_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    identity = _start_parent(store, "external")
    monkeypatch.setattr(
        "astrbot.core.agent.tool_gateway.get_agent_evidence_store", lambda: store
    )

    async def executor(tool, run_context, **arguments):
        del tool, run_context, arguments
        yield "external result"

    await _collect(
        ToolGateway.invoke(
            executor,
            _tool("external_tool"),
            _context(),
            run_identity=identity,
        )
    )

    trace = store.get_trace(identity.trace_id)
    assert trace is not None
    assert trace["run"]["run_id"] == identity.run_id
    assert trace["run"]["runtime_instance_id"] == identity.runtime_instance_id
    assert trace["run"]["final_status"] in {None, ""}
    assert trace["run"]["finished_at"] is None


def test_gateway_rejects_incomplete_identity() -> None:
    with pytest.raises(ValueError, match="run_id"):
        RunIdentity(trace_id="trace", run_id=" ", runtime_instance_id="runtime")
    with pytest.raises(ValueError, match="runtime_instance_id"):
        RunIdentity(trace_id="trace", run_id="run", runtime_instance_id=" ")


@pytest.mark.asyncio
async def test_standalone_gateway_owns_and_finishes_fallback_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    monkeypatch.setattr(
        "astrbot.core.agent.tool_gateway.get_agent_evidence_store", lambda: store
    )

    async def executor(tool, run_context, **arguments):
        del tool, run_context, arguments
        yield "standalone result"

    outcomes = await _collect(
        ToolGateway.invoke(
            executor,
            _tool("standalone_tool"),
            _context(),
            standalone=True,
        )
    )

    assert len(outcomes) == 1
    runs = _rows(store, "SELECT * FROM agent_runs")
    attempts = _rows(store, "SELECT * FROM tool_attempts")
    assert len(runs) == 1
    assert len(attempts) == 1
    assert runs[0]["trace_id"] == attempts[0]["trace_id"]
    assert runs[0]["run_id"] == attempts[0]["run_id"]
    assert runs[0]["runtime_instance_id"] == attempts[0]["runtime_instance_id"]
    assert runs[0]["final_status"] == "COMPLETED"


@pytest.mark.asyncio
async def test_evidence_is_written_before_attempt_finish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    identity = _start_parent(store, "order")
    order: list[str] = []
    record_evidence = store.record_evidence
    finish_attempt = store.finish_attempt

    def recording_evidence(*args, **kwargs):
        order.append("evidence")
        return record_evidence(*args, **kwargs)

    def recording_finish(*args, **kwargs):
        order.append("finish")
        return finish_attempt(*args, **kwargs)

    monkeypatch.setattr(store, "record_evidence", recording_evidence)
    monkeypatch.setattr(store, "finish_attempt", recording_finish)
    monkeypatch.setattr(
        "astrbot.core.agent.tool_gateway.get_agent_evidence_store", lambda: store
    )

    async def executor(tool, run_context, **arguments):
        del tool, run_context, arguments
        yield "ordered result"

    outcomes = await _collect(
        ToolGateway.invoke(
            executor,
            _tool("ordered_tool"),
            _context(),
            run_identity=identity,
        )
    )

    assert order == ["evidence", "finish"]
    assert outcomes[0].result_valid is True
    assert outcomes[0].evidence_ids


@pytest.mark.asyncio
async def test_success_without_evidence_is_invalid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    identity = _start_parent(store, "no-evidence")
    monkeypatch.setattr(
        "astrbot.core.agent.tool_gateway.get_agent_evidence_store", lambda: store
    )

    def fail_evidence(*args, **kwargs):
        del args, kwargs
        raise RuntimeError("evidence unavailable")

    monkeypatch.setattr(store, "record_evidence", fail_evidence)

    async def executor(tool, run_context, **arguments):
        del tool, run_context, arguments
        yield "content without persisted evidence"

    outcomes = await _collect(
        ToolGateway.invoke(
            executor,
            _tool("unverified_tool"),
            _context(),
            run_identity=identity,
        )
    )

    assert outcomes[0].status == "success"
    assert outcomes[0].result_valid is False
    assert outcomes[0].result_status == "unverified"
    attempt = _rows(store, "SELECT * FROM tool_attempts")[0]
    assert attempt["result_valid"] == 0
    assert attempt["result_status"] == "unverified"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("raw", "expected_status", "expected_result_status"),
    [
        (None, "empty", "empty"),
        ("", "empty", "empty"),
        (
            ToolOutcome(
                status="failed",
                result_status="unavailable",
                error_code="tool_unavailable",
            ),
            "failed",
            "unavailable",
        ),
    ],
)
async def test_invalid_terminal_results_finish_one_attempt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    raw,
    expected_status: str,
    expected_result_status: str,
) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    identity = _start_parent(store, f"invalid-{expected_result_status}")
    monkeypatch.setattr(
        "astrbot.core.agent.tool_gateway.get_agent_evidence_store", lambda: store
    )

    async def executor(tool, run_context, **arguments):
        del tool, run_context, arguments
        yield raw

    outcomes = await _collect(
        ToolGateway.invoke(
            executor,
            _tool(f"invalid_{expected_result_status}"),
            _context(),
            run_identity=identity,
        )
    )

    attempt = _rows(store, "SELECT * FROM tool_attempts")[0]
    assert outcomes[0].status == expected_status
    assert outcomes[0].result_valid is False
    assert attempt["status"] == "completed"
    assert attempt["execution_status"] == expected_status
    assert attempt["result_status"] == expected_result_status
    assert attempt["result_valid"] == 0
    assert attempt["finished_at"] is not None


@pytest.mark.asyncio
async def test_unavailable_tool_finishes_unique_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    identity = _start_parent(store, "unavailable")
    monkeypatch.setattr(
        "astrbot.core.agent.tool_gateway.get_agent_evidence_store", lambda: store
    )
    executed = False

    async def executor(tool, run_context, **arguments):
        nonlocal executed
        del tool, run_context, arguments
        executed = True
        yield "must not run"

    outcomes = await _collect(
        ToolGateway.invoke(
            executor,
            _tool("missing_tool", active=False),
            _context(),
            run_identity=identity,
        )
    )

    attempt = _rows(store, "SELECT * FROM tool_attempts")[0]
    assert executed is False
    assert outcomes[0].status == "failed"
    assert outcomes[0].result_status == "unavailable"
    assert attempt["execution_status"] == "failed"
    assert attempt["result_valid"] == 0
    assert attempt["finished_at"] is not None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failure", "expected_status"),
    [
        (RuntimeError("boom"), "failed"),
        (asyncio.TimeoutError(), "timeout"),
    ],
)
async def test_exception_and_timeout_close_same_attempt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: BaseException,
    expected_status: str,
) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    identity = _start_parent(store, f"failure-{expected_status}")
    monkeypatch.setattr(
        "astrbot.core.agent.tool_gateway.get_agent_evidence_store", lambda: store
    )

    async def executor(tool, run_context, **arguments):
        del tool, run_context, arguments
        raise failure
        yield

    outcomes = await _collect(
        ToolGateway.invoke(
            executor,
            _tool(f"failure_{expected_status}"),
            _context(),
            run_identity=identity,
        )
    )

    attempts = _rows(store, "SELECT * FROM tool_attempts")
    assert len(attempts) == 1
    assert outcomes[0].status == expected_status
    assert attempts[0]["execution_status"] == expected_status
    assert attempts[0]["result_valid"] == 0
    assert attempts[0]["finished_at"] is not None


@pytest.mark.asyncio
async def test_cancel_finishes_same_attempt_and_propagates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    identity = _start_parent(store, "cancel")
    monkeypatch.setattr(
        "astrbot.core.agent.tool_gateway.get_agent_evidence_store", lambda: store
    )
    started = asyncio.Event()

    async def executor(tool, run_context, **arguments):
        del tool, run_context, arguments
        started.set()
        await asyncio.Event().wait()
        yield

    task = asyncio.create_task(
        _collect(
            ToolGateway.invoke(
                executor,
                _tool("cancel_tool"),
                _context(),
                run_identity=identity,
            )
        )
    )
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    attempts = _rows(store, "SELECT * FROM tool_attempts")
    assert len(attempts) == 1
    assert attempts[0]["execution_status"] == "cancelled"
    assert attempts[0]["result_valid"] == 0
    assert attempts[0]["finished_at"] is not None


@pytest.mark.asyncio
async def test_generator_failure_does_not_leave_running_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    identity = _start_parent(store, "generator-failure")
    monkeypatch.setattr(
        "astrbot.core.agent.tool_gateway.get_agent_evidence_store", lambda: store
    )

    async def executor(tool, run_context, **arguments):
        del tool, run_context, arguments
        yield "partial"
        raise RuntimeError("generator failed")

    outcomes = await _collect(
        ToolGateway.invoke(
            executor,
            _tool("generator_failure_tool"),
            _context(),
            run_identity=identity,
        )
    )

    attempt = _rows(store, "SELECT * FROM tool_attempts")[0]
    assert outcomes[0].status == "failed"
    assert attempt["execution_status"] == "failed"
    assert attempt["finished_at"] is not None
    assert (
        _rows(
            store,
            "SELECT attempt_id FROM tool_attempts WHERE status='running' OR finished_at IS NULL",
        )
        == []
    )


@pytest.mark.asyncio
async def test_concurrent_runs_do_not_mix_attempts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    identities = [_start_parent(store, f"concurrent-{index}") for index in range(8)]
    monkeypatch.setattr(
        "astrbot.core.agent.tool_gateway.get_agent_evidence_store", lambda: store
    )

    async def invoke(index: int) -> ToolOutcome:
        async def executor(tool, run_context, **arguments):
            del tool, run_context, arguments
            await asyncio.sleep(0)
            yield f"result-{index}"

        return (
            await _collect(
                ToolGateway.invoke(
                    executor,
                    _tool(f"concurrent_tool_{index}"),
                    _context(f"private:concurrent-{index}"),
                    run_identity=identities[index],
                )
            )
        )[0]

    outcomes = await asyncio.gather(*(invoke(index) for index in range(8)))
    attempts = _rows(store, "SELECT * FROM tool_attempts ORDER BY trace_id")
    assert len(outcomes) == len(attempts) == len(identities)
    expected = {
        (identity.trace_id, identity.run_id, identity.runtime_instance_id)
        for identity in identities
    }
    actual = {
        (row["trace_id"], row["run_id"], row["runtime_instance_id"]) for row in attempts
    }
    assert actual == expected
    assert all(row["finished_at"] is not None for row in attempts)


def test_gateway_is_only_production_attempt_writer() -> None:
    root = Path(__file__).parents[2] / "astrbot" / "core"
    calls: dict[str, list[str]] = {"start_attempt(": [], "finish_attempt(": []}
    for path in root.rglob("*.py"):
        if path.name == "evidence_store.py":
            continue
        text = path.read_text(encoding="utf-8")
        for needle in calls:
            if needle in text:
                calls[needle].append(path.as_posix())
    assert calls == {
        "start_attempt(": [(root / "agent" / "tool_gateway.py").as_posix()],
        "finish_attempt(": [(root / "agent" / "tool_gateway.py").as_posix()],
    }


def test_runner_and_background_executor_do_not_write_attempts_or_nest_gateway() -> None:
    runner_source = (
        Path(__file__).parents[2]
        / "astrbot"
        / "core"
        / "agent"
        / "runners"
        / "tool_loop_agent_runner.py"
    ).read_text(encoding="utf-8")
    background_source = inspect.getsource(FunctionToolExecutor._execute_background)
    assert "start_attempt" not in runner_source
    assert "finish_attempt" not in runner_source
    assert "ToolGateway.invoke" not in background_source
    assert "start_attempt" not in background_source
    assert "finish_attempt" not in background_source
    assert "standalone=True" not in background_source


@pytest.mark.asyncio
async def test_regular_background_returns_job_id_before_executor_finishes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    identity = _start_parent(store, "detached")
    monkeypatch.setattr(
        "astrbot.core.agent.tool_gateway.get_agent_evidence_store", lambda: store
    )
    manager = AgentJobManager(tmp_path / "jobs.db")
    monkeypatch.setattr(
        "astrbot.core.astr_agent_tool_exec.get_agent_job_manager", lambda: manager
    )
    started = asyncio.Event()
    release = asyncio.Event()

    async def handler(event):
        del event
        started.set()
        await release.wait()
        return "detached result"

    tool = FunctionTool(
        name="detached_background_tool",
        description="Detached background test.",
        parameters={"type": "object", "properties": {}},
        handler=handler,
        is_background_task=True,
        background_timeout_seconds=5,
    )
    event = _Event()
    outcomes = await _collect(
        ToolGateway.invoke(
            FunctionToolExecutor.execute,
            tool,
            ContextWrapper(context=SimpleNamespace(event=event), tool_call_timeout=5),
            run_identity=identity,
        )
    )

    assert len(outcomes) == 1
    job_id = _job_id_from_outcome(outcomes[0])
    assert job_id
    assert manager.get(job_id).status in {"queued", "running"}
    await started.wait()
    assert manager.get(job_id).status == "running"
    release.set()
    completed = await _wait_for_job(manager, job_id)
    assert completed.status == "succeeded"
    assert completed.result == "detached result"
    assert len(_rows(store, "SELECT * FROM tool_attempts")) == 1
    assert len(_rows(store, "SELECT * FROM agent_runs")) == 1
    assert event.sent_messages
    assert "\u5df2\u5b8c\u6210" in event.sent_messages[-1]
    await manager.shutdown()


@pytest.mark.asyncio
async def test_gateway_preserves_background_structured_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    identity = _start_parent(store, "structured-background")
    monkeypatch.setattr(
        "astrbot.core.agent.tool_gateway.get_agent_evidence_store", lambda: store
    )
    manager = AgentJobManager(tmp_path / "jobs.db")
    monkeypatch.setattr(
        "astrbot.core.astr_agent_tool_exec.get_agent_job_manager", lambda: manager
    )
    release = asyncio.Event()

    async def handler(event):
        del event
        await release.wait()
        return "structured result"

    tool = FunctionTool(
        name="structured_background_tool",
        description="Structured background gateway test.",
        parameters={"type": "object", "properties": {}},
        handler=handler,
        is_background_task=True,
        background_timeout_seconds=5,
    )
    outcomes = await _collect(
        ToolGateway.invoke(
            FunctionToolExecutor.execute,
            tool,
            _context(timeout=5),
            run_identity=identity,
        )
    )

    assert len(outcomes) == 1
    outcome = outcomes[0]
    structured = outcome.structured_content
    assert isinstance(structured, dict)
    assert structured == outcome.result.structuredContent
    assert structured["kind"] == "background_job_submission"
    assert structured["background_submission"] is True
    assert isinstance(structured["job_status"], str)
    assert structured["job_status"] in {"queued", "running"}
    job_id = _job_id_from_outcome(outcome)
    visible_text = outcome.content
    assert f"job_id={job_id}." in visible_text
    assert manager.get(job_id) is not None
    assert len(_rows(store, "SELECT * FROM agent_runs")) == 1
    assert len(_rows(store, "SELECT * FROM tool_attempts")) == 1

    release.set()
    completed = await _wait_for_job(manager, job_id)
    assert completed.status == "succeeded"
    assert len(_rows(store, "SELECT * FROM tool_attempts")) == 1
    await manager.shutdown()


@pytest.mark.asyncio
async def test_regular_background_job_failure_is_recorded_without_second_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    identity = _start_parent(store, "detached-failure")
    monkeypatch.setattr(
        "astrbot.core.agent.tool_gateway.get_agent_evidence_store", lambda: store
    )
    manager = AgentJobManager(tmp_path / "jobs.db")
    monkeypatch.setattr(
        "astrbot.core.astr_agent_tool_exec.get_agent_job_manager", lambda: manager
    )

    async def handler(event):
        del event
        raise RuntimeError("detached failure")

    tool = FunctionTool(
        name="detached_failure_tool",
        description="Detached failure test.",
        parameters={"type": "object", "properties": {}},
        handler=handler,
        is_background_task=True,
        background_timeout_seconds=5,
    )
    outcomes = await _collect(
        ToolGateway.invoke(
            FunctionToolExecutor.execute,
            tool,
            _context(timeout=5),
            run_identity=identity,
        )
    )
    job_id = _job_id_from_outcome(outcomes[0])
    completed = await _wait_for_job(manager, job_id)
    assert completed.status == "failed"
    assert completed.error_code == "internal_error"
    attempts = _rows(store, "SELECT * FROM tool_attempts")
    assert len(attempts) == 1
    assert attempts[0]["execution_status"] == "success"
    assert attempts[0]["finished_at"] is not None
    await manager.shutdown()


@pytest.mark.asyncio
async def test_background_success_uses_outer_identity_and_one_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    identity = _start_parent(store, "background-success")
    monkeypatch.setattr(
        "astrbot.core.agent.tool_gateway.get_agent_evidence_store", lambda: store
    )
    manager = AgentJobManager(tmp_path / "jobs.db")
    monkeypatch.setattr(
        "astrbot.core.astr_agent_tool_exec.get_agent_job_manager", lambda: manager
    )

    async def handler(event, value: str):
        del event
        return f"background:{value}"

    tool = FunctionTool(
        name="background_success_tool",
        description="Background success test.",
        parameters={
            "type": "object",
            "properties": {"value": {"type": "string"}},
            "required": ["value"],
            "additionalProperties": False,
        },
        handler=handler,
        is_background_task=True,
        background_timeout_seconds=5,
    )
    outcomes = await _collect(
        ToolGateway.invoke(
            FunctionToolExecutor.execute,
            tool,
            _context(timeout=5),
            run_identity=identity,
            value="ok",
        )
    )

    assert len(outcomes) == 1
    job_id = _job_id_from_outcome(outcomes[0])
    completed = await _wait_for_job(manager, job_id)
    attempts = _rows(store, "SELECT * FROM tool_attempts")
    runs = _rows(store, "SELECT * FROM agent_runs")
    evidence = _rows(store, "SELECT * FROM evidence_records")
    assert completed.status == "succeeded"
    assert completed.result == "background:ok"
    assert len(attempts) == 1
    assert len(runs) == 1
    assert len(evidence) == 1
    assert attempts[0]["trace_id"] == identity.trace_id
    assert attempts[0]["run_id"] == identity.run_id
    assert attempts[0]["runtime_instance_id"] == identity.runtime_instance_id
    assert evidence[0]["attempt_id"] == attempts[0]["attempt_id"]
    assert evidence[0]["trace_id"] == identity.trace_id
    assert outcomes[0].result_valid is True
    assert "Background task submitted" in outcomes[0].content
    assert "completed" not in outcomes[0].content.lower()
    await manager.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["exception", "timeout"])
async def test_background_failure_paths_close_one_attempt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    identity = _start_parent(store, f"background-{mode}")
    monkeypatch.setattr(
        "astrbot.core.agent.tool_gateway.get_agent_evidence_store", lambda: store
    )
    manager = AgentJobManager(tmp_path / "jobs.db")
    monkeypatch.setattr(
        "astrbot.core.astr_agent_tool_exec.get_agent_job_manager", lambda: manager
    )

    async def handler(event):
        del event
        if mode == "timeout":
            await asyncio.sleep(2)
        raise RuntimeError("background failed")

    tool = FunctionTool(
        name=f"background_{mode}_tool",
        description="Background failure test.",
        parameters={"type": "object", "properties": {}},
        handler=handler,
        is_background_task=True,
        background_timeout_seconds=1,
    )
    outcomes = await _collect(
        ToolGateway.invoke(
            FunctionToolExecutor.execute,
            tool,
            _context(timeout=5),
            run_identity=identity,
        )
    )
    job_id = _job_id_from_outcome(outcomes[0])
    completed = await _wait_for_job(manager, job_id)
    attempts = _rows(store, "SELECT * FROM tool_attempts")
    assert outcomes[0].status == "success"
    assert completed.status == ("expired" if mode == "timeout" else "failed")
    assert len(attempts) == 1
    assert attempts[0]["execution_status"] == "success"
    assert attempts[0]["finished_at"] is not None
    assert attempts[0]["result_valid"] == 1
    await manager.shutdown()


@pytest.mark.asyncio
async def test_background_cancel_is_managed_by_job_manager_without_second_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    identity = _start_parent(store, "background-cancel")
    monkeypatch.setattr(
        "astrbot.core.agent.tool_gateway.get_agent_evidence_store", lambda: store
    )
    manager = AgentJobManager(tmp_path / "jobs.db")
    monkeypatch.setattr(
        "astrbot.core.astr_agent_tool_exec.get_agent_job_manager", lambda: manager
    )
    started = asyncio.Event()

    async def handler(event):
        del event
        started.set()
        await asyncio.Event().wait()

    tool = FunctionTool(
        name="background_cancel_tool",
        description="Background cancellation test.",
        parameters={"type": "object", "properties": {}},
        handler=handler,
        is_background_task=True,
        background_timeout_seconds=5,
    )
    outcomes = await _collect(
        ToolGateway.invoke(
            FunctionToolExecutor.execute,
            tool,
            _context(timeout=5),
            run_identity=identity,
        )
    )
    job_id = _job_id_from_outcome(outcomes[0])
    await started.wait()
    cancelled, message = await manager.cancel(
        job_id, requester_id="unknown:gate2b1-user"
    )
    assert cancelled is True
    assert message == "Job cancelled."
    completed = await _wait_for_job(manager, job_id)
    attempts = _rows(store, "SELECT * FROM tool_attempts")
    assert completed.status == "cancelled"
    assert len(attempts) == 1
    assert attempts[0]["execution_status"] == "success"
    assert attempts[0]["finished_at"] is not None
    await manager.shutdown()


@pytest.mark.asyncio
async def test_background_generator_failure_updates_job_without_running_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    identity = _start_parent(store, "background-generator")
    monkeypatch.setattr(
        "astrbot.core.agent.tool_gateway.get_agent_evidence_store", lambda: store
    )
    manager = AgentJobManager(tmp_path / "jobs.db")
    monkeypatch.setattr(
        "astrbot.core.astr_agent_tool_exec.get_agent_job_manager", lambda: manager
    )

    async def handler(event):
        del event
        yield "partial"
        raise RuntimeError("background generator failed")

    tool = FunctionTool(
        name="background_generator_tool",
        description="Background generator failure test.",
        parameters={"type": "object", "properties": {}},
        handler=handler,
        is_background_task=True,
        background_timeout_seconds=5,
    )
    outcomes = await _collect(
        ToolGateway.invoke(
            FunctionToolExecutor.execute,
            tool,
            _context(timeout=5),
            run_identity=identity,
        )
    )
    job_id = _job_id_from_outcome(outcomes[0])
    completed = await _wait_for_job(manager, job_id)
    attempts = _rows(store, "SELECT * FROM tool_attempts")
    assert completed.status == "failed"
    assert len(attempts) == 1
    assert attempts[0]["execution_status"] == "success"
    assert attempts[0]["finished_at"] is not None
    assert (
        _rows(
            store,
            "SELECT attempt_id FROM tool_attempts WHERE status='running' OR finished_at IS NULL",
        )
        == []
    )
    await manager.shutdown()


@pytest.mark.asyncio
async def test_tmp_database_gate2b1_consistency_queries_are_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    identity = _start_parent(store, "consistency")
    monkeypatch.setattr(
        "astrbot.core.agent.tool_gateway.get_agent_evidence_store", lambda: store
    )

    async def executor(tool, run_context, **arguments):
        del tool, run_context, arguments
        yield "consistent result"

    outcomes = await _collect(
        ToolGateway.invoke(
            executor,
            _tool("consistency_tool"),
            _context(),
            run_identity=identity,
        )
    )
    assert outcomes[0].result_valid is True

    with sqlite3.connect(tmp_path / "evidence.db") as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        checks = {
            "orphan_attempts": conn.execute(
                """
                SELECT COUNT(*)
                FROM tool_attempts AS attempt
                LEFT JOIN agent_runs AS run ON run.trace_id = attempt.trace_id
                WHERE run.trace_id IS NULL
                """
            ).fetchone()[0],
            "empty_run_id": conn.execute(
                "SELECT COUNT(*) FROM tool_attempts WHERE TRIM(run_id) = ''"
            ).fetchone()[0],
            "empty_runtime_instance_id": conn.execute(
                """
                SELECT COUNT(*) FROM tool_attempts
                WHERE TRIM(runtime_instance_id) = ''
                """
            ).fetchone()[0],
            "trace_mismatch": conn.execute(
                """
                SELECT COUNT(*)
                FROM evidence_records AS evidence
                JOIN tool_attempts AS attempt
                  ON attempt.attempt_id = evidence.attempt_id
                WHERE evidence.trace_id <> attempt.trace_id
                """
            ).fetchone()[0],
            "run_id_mismatch": conn.execute(
                """
                SELECT COUNT(*)
                FROM tool_attempts AS attempt
                JOIN agent_runs AS run ON run.trace_id = attempt.trace_id
                WHERE attempt.run_id <> run.run_id
                """
            ).fetchone()[0],
            "runtime_instance_mismatch": conn.execute(
                """
                SELECT COUNT(*)
                FROM tool_attempts AS attempt
                JOIN agent_runs AS run ON run.trace_id = attempt.trace_id
                WHERE attempt.runtime_instance_id <> run.runtime_instance_id
                """
            ).fetchone()[0],
            "duplicate_logical_attempts": conn.execute(
                """
                SELECT COUNT(*)
                FROM (
                    SELECT trace_id, run_id, runtime_instance_id,
                           tool_name, arguments_hash
                    FROM tool_attempts
                    GROUP BY trace_id, run_id, runtime_instance_id,
                             tool_name, arguments_hash
                    HAVING COUNT(*) > 1
                )
                """
            ).fetchone()[0],
            "terminal_outcome_still_running": conn.execute(
                """
                SELECT COUNT(*)
                FROM tool_attempts
                WHERE TRIM(execution_status) <> ''
                  AND (status = 'running' OR finished_at IS NULL)
                """
            ).fetchone()[0],
            "forced_false_violations": conn.execute(
                """
                SELECT COUNT(*)
                FROM tool_attempts
                WHERE result_valid = 1
                  AND (
                    LOWER(execution_status) IN (
                        'failed', 'timeout', 'timed_out', 'cancelled'
                    )
                    OR LOWER(result_status) IN (
                        'empty', 'invalid', 'unavailable', 'stale',
                        'unknown', 'unverified'
                    )
                  )
                """
            ).fetchone()[0],
        }
        foreign_key_violations = len(
            conn.execute("PRAGMA foreign_key_check").fetchall()
        )

    assert checks == dict.fromkeys(checks, 0)
    assert foreign_key_violations == 0
