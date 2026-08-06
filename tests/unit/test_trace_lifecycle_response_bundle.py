"""Regression coverage for per-invocation Agent traces and visible replies."""

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from astrbot.core.agent.evidence_store import AgentEvidenceStore
from astrbot.core.agent.hooks import BaseAgentRunHooks
from astrbot.core.agent.run_context import ContextWrapper
from astrbot.core.agent.runners.tool_loop_agent_runner import ToolLoopAgentRunner
from astrbot.core.astr_agent_run_util import run_agent
from astrbot.core.message.message_event_result import MessageChain
from astrbot.core.pipeline.respond.stage import RespondStage
from astrbot.core.provider.entities import ProviderRequest


class _Provider:
    provider_config = {"id": "test", "max_context_tokens": 0}


class _Event:
    def __init__(self, event_correlation_id: str = "event-correlation") -> None:
        self.extras: dict[str, object] = {}
        self.unified_msg_origin = "test:FriendMessage:session"
        self.claim_sequence = 0
        self.event_correlation_id = event_correlation_id

    def get_extra(self, key: str, default=None):
        return self.extras.get(key, default)

    def set_extra(self, key: str, value) -> None:
        self.extras[key] = value

    def get_sender_id(self) -> str:
        return "test-user"

    def start_agent_claim_binding(self, identity):
        self.claim_sequence += 1
        return identity.event_binding_id, self.claim_sequence


class _Hooks(BaseAgentRunHooks):
    async def on_agent_begin(self, run_context) -> None:
        return None

    async def on_tool_start(self, run_context, tool, tool_args) -> None:
        return None

    async def on_tool_end(self, run_context, tool, tool_args, tool_result) -> None:
        return None

    async def on_agent_done(self, run_context, llm_response) -> None:
        return None


async def _reset_runner(runner: ToolLoopAgentRunner, event: _Event, **kwargs) -> None:
    """Initialize one minimal Runner invocation against the same event.

    Args:
        runner: Runner to initialize.
        event: Reused inbound event.
        **kwargs: Optional continuation behavior.
    """

    await runner.reset(
        provider=_Provider(),
        request=ProviderRequest(prompt="test", contexts=[]),
        run_context=ContextWrapper(context=SimpleNamespace(event=event)),
        tool_executor=SimpleNamespace(),
        agent_hooks=_Hooks(),
        **kwargs,
    )


@pytest.mark.asyncio
async def test_reused_event_gets_new_trace_and_parent_link(
    monkeypatch, tmp_path
) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    monkeypatch.setattr(
        "astrbot.core.agent.runners.tool_loop_agent_runner.get_agent_evidence_store",
        lambda: store,
    )
    event = _Event()

    first = ToolLoopAgentRunner()
    await _reset_runner(first, event)
    second = ToolLoopAgentRunner()
    await _reset_runner(second, event)

    assert first.trace_id != second.trace_id
    assert first._evidence_run_id != second._evidence_run_id
    assert store.get_trace(first.trace_id)["run"]["parent_trace_id"] == ""
    assert store.get_trace(second.trace_id)["run"]["parent_trace_id"] == first.trace_id

    continuation = ToolLoopAgentRunner()
    await _reset_runner(continuation, event, continue_existing_run=True)
    assert continuation.trace_id == second.trace_id
    assert continuation._evidence_run_id == second._evidence_run_id


@pytest.mark.asyncio
async def test_cross_event_trace_metadata_never_creates_a_parent_link(
    monkeypatch, tmp_path
) -> None:
    """Test that stale event metadata cannot parent a different inbound event."""
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    monkeypatch.setattr(
        "astrbot.core.agent.runners.tool_loop_agent_runner.get_agent_evidence_store",
        lambda: store,
    )
    first_event = _Event("event-first")
    first = ToolLoopAgentRunner()
    await _reset_runner(first, first_event)

    second_event = _Event("event-second")
    for key, value in first_event.extras.items():
        second_event.set_extra(key, value)
    second = ToolLoopAgentRunner()
    await _reset_runner(second, second_event)

    assert second.trace_id != first.trace_id
    assert store.get_trace(second.trace_id)["run"]["parent_trace_id"] == ""


def test_response_bundle_allows_segments_but_rejects_second_runner(tmp_path) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    first = {
        "event_correlation_id": "event-a",
        "bundle_id": "bundle-a",
        "trace_id": "trace-a",
        "run_id": "run-a",
    }
    assert store.claim_response_bundle(**first)
    assert store.claim_response_bundle(**first)  # image and text share one bundle
    assert not store.claim_response_bundle(
        event_correlation_id="event-a",
        bundle_id="bundle-b",
        trace_id="trace-b",
        run_id="run-b",
    )


def test_concurrent_response_bundles_have_one_winner(tmp_path) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")

    def claim(suffix: str) -> bool:
        return store.claim_response_bundle(
            event_correlation_id="event-concurrent",
            bundle_id=f"bundle-{suffix}",
            trace_id=f"trace-{suffix}",
            run_id=f"run-{suffix}",
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(claim, ("first", "second")))
    assert outcomes.count(True) == 1


def test_restart_uses_a_new_trace_and_preserves_trace_invariant(tmp_path) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    assert store.start_run(
        trace_id="trace-before-restart",
        run_id="run-before-restart",
        runtime_instance_id="runtime-before-restart",
        session_id="session",
        principal_id="principal",
        goal="goal",
        route="standard",
    )
    with pytest.raises(ValueError, match="trace_id association conflict"):
        store.start_run(
            trace_id="trace-before-restart",
            run_id="run-after-restart",
            runtime_instance_id="runtime-after-restart",
            session_id="session",
            principal_id="principal",
            goal="goal",
            route="standard",
        )
    assert store.start_run(
        trace_id="trace-after-restart",
        run_id="run-after-restart",
        runtime_instance_id="runtime-after-restart",
        session_id="session",
        principal_id="principal",
        goal="goal",
        route="standard",
    )


@pytest.mark.asyncio
async def test_second_visible_response_is_suppressed_before_send() -> None:
    sent = 0

    class _ResponseEvent:
        def claim_visible_response_bundle(self) -> bool:
            return False

        def build_terminal_delivery_request(self, chain):
            return None

        def agent_delivery_scope(self, *args, **kwargs):
            from contextlib import nullcontext

            return nullcontext()

        async def send(self, chain) -> None:
            nonlocal sent
            sent += 1

    await RespondStage()._send_terminal_chain(
        _ResponseEvent(),
        MessageChain().message("safe-test"),
        segment_index=None,
        segment_count=None,
    )
    assert sent == 0


@pytest.mark.asyncio
async def test_internal_error_after_bundle_does_not_become_a_user_message(
    caplog,
) -> None:
    secret = "test-secret-must-not-appear"

    class _FailingRunner:
        streaming = False
        _run_deadline_monotonic = None
        agent_hooks = _Hooks()

        def __init__(self) -> None:
            self.run_context = SimpleNamespace(
                context=SimpleNamespace(event=_ErrorEvent())
            )

        async def step(self):
            raise RuntimeError(secret)
            yield None

        def done(self) -> bool:
            return False

        def request_stop(self) -> None:
            return None

    class _ErrorEvent:
        def __init__(self) -> None:
            self.result = None

        def has_visible_response_bundle(self) -> bool:
            return True

        def set_extra(self, key: str, value) -> None:
            return None

        def set_result(self, value) -> None:
            self.result = value

    runner = _FailingRunner()
    assert [item async for item in run_agent(runner)] == []
    assert runner.run_context.context.event.result is None
    assert secret not in caplog.text
