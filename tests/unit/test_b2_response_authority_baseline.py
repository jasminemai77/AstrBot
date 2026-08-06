"""B2.1 baseline coverage for the current native response authority chain."""

from __future__ import annotations

import pytest

from astrbot.core.agent.route_execution_plan import (
    ROUTE_EXECUTION_PLAN_EXTRA_KEY,
    RouteExecutionPlan,
    RoutePlanState,
)
from astrbot.core.message.components import Plain
from astrbot.core.message.message_event_result import MessageChain, MessageEventResult
from astrbot.core.pipeline.respond import stage as respond_stage_module
from astrbot.core.pipeline.respond.stage import RespondStage
from data.plugins.astrbot_plugin_semantic_router.main import SemanticRouterPlugin


class _ResponseEvent:
    """Minimal event that exercises RespondStage through its real send method."""

    def __init__(self) -> None:
        self.extras: dict[str, object] = {}
        self.result: MessageEventResult | None = None
        self.send_calls = 0
        self.stop_calls = 0
        self.delivery_reservations = 0
        self.delivery_commits = 0

    def get_extra(self, key: str, default=None):
        """Read event-local metadata."""

        return self.extras.get(key, default)

    def set_extra(self, key: str, value) -> None:
        """Write event-local metadata."""

        self.extras[key] = value

    def get_result(self) -> MessageEventResult | None:
        """Return the result RespondStage should process."""

        return self.result

    def set_result(self, result: MessageEventResult) -> None:
        """Set a normal event result."""

        self.result = result

    def clear_result(self) -> None:
        """Clear the event result."""

        self.result = None

    def get_sender_name(self) -> str:
        """Return a test sender name."""

        return "test-user"

    def get_sender_id(self) -> str:
        """Return a test sender identifier."""

        return "test-user"

    def get_platform_name(self) -> str:
        """Return a platform eligible for segmented replies."""

        return "test"

    def _outline_chain(self, chain) -> str:
        """Render a deterministic chain outline for RespondStage."""

        return repr(chain)

    def claim_visible_response_bundle(self) -> bool:
        """Represent the current response-bundle prerequisite."""

        if self.extras.get("agent_response_bundle_claimed", False):
            return False
        self.extras["agent_response_bundle_claimed"] = True
        return True

    def build_terminal_delivery_request(self, chain):
        """Keep this baseline on the ordinary non-Canary path."""

        del chain
        return None

    def reserve_visible_delivery(self) -> bool:
        """Track legacy routed delivery reservations."""

        self.delivery_reservations += 1
        return True

    def commit_visible_delivery(self) -> bool:
        """Track legacy routed delivery commits."""

        self.delivery_commits += 1
        return True

    def release_visible_delivery(self) -> None:
        """Keep the legacy release hook available to the stage."""

        return None

    def agent_delivery_scope(self, *args, **kwargs):
        """Provide the stage's normal delivery context manager."""

        del args, kwargs
        from contextlib import nullcontext

        return nullcontext()

    async def send(self, chain: MessageChain) -> None:
        """Record the actual event send invoked by RespondStage."""

        assert chain
        self.send_calls += 1

    def stop_event(self) -> None:
        """Record terminal behavior requested by legacy routed delivery."""

        self.stop_calls += 1


def _stage() -> RespondStage:
    """Build a RespondStage with deterministic non-segmented settings."""

    stage = RespondStage()
    stage.config = {"provider_settings": {}}
    stage.platform_settings = {}
    stage.enable_seg = False
    stage.only_llm_result = False
    stage.interval_method = "random"
    stage.interval = [0, 0]
    class _FixtureDispatcher:
        async def send(self, event, chain):
            await event.send(chain)

        async def send_streaming(self, event, generator, use_fallback=False):
            await event.send_streaming(generator, use_fallback=use_fallback)

    stage.reply_dispatcher = _FixtureDispatcher()
    return stage


async def _no_hook(*_args, **_kwargs) -> bool:
    """Avoid extension hooks while testing the response stage itself."""

    return False


@pytest.mark.asyncio
async def test_unplanned_event_result_uses_one_respond_stage_send(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Record the existing no-Route-Plan ordinary response baseline."""

    event = _ResponseEvent()
    event.set_result(MessageEventResult(chain=[Plain("answer")]))
    monkeypatch.setattr(respond_stage_module, "call_event_hook", _no_hook)

    await _stage().process(event)

    assert event.send_calls == 1
    assert event.stop_calls == 0
    assert event.delivery_reservations == 0
    assert event.delivery_commits == 0
    assert event.get_extra("route_delivery_committed") is None
    assert event.get_extra("event_terminal_state") is None


@pytest.mark.asyncio
async def test_committed_route_plan_no_longer_blocks_ordinary_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Allow an ordinary result despite a historical committed Route Plan."""

    event = _ResponseEvent()
    event.set_result(MessageEventResult(chain=[Plain("answer")]))
    event.set_extra(
        ROUTE_EXECUTION_PLAN_EXTRA_KEY,
        RouteExecutionPlan.create(
            intent_id="intent",
            route_kind="TEXT",
            selected_tier="STANDARD",
            selected_provider_id="provider",
            provider_protocol="CONFIGURED",
            execution_mode="PROVIDER_REPLY",
        ),
    )
    monkeypatch.setattr(respond_stage_module, "call_event_hook", _no_hook)

    await _stage().process(event)

    assert event.send_calls == 1
    assert event.stop_calls == 0
    assert event.delivery_reservations == 0
    assert event.delivery_commits == 0
    assert event.get_extra("route_delivery_committed") is None
    assert event.get_extra("event_terminal_state") is None


@pytest.mark.asyncio
async def test_semantic_metadata_does_not_block_ordinary_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Allow ordinary delivery when B1 semantic metadata is present."""

    event = _ResponseEvent()
    event.set_result(MessageEventResult(chain=[Plain("answer")]))
    event.set_extra(
        "semantic_router_metadata",
        {
            "intent_id": "intent",
            "route_kind": "TEXT",
            "preferred_tier": "STANDARD",
        },
    )
    monkeypatch.setattr(respond_stage_module, "call_event_hook", _no_hook)

    await _stage().process(event)

    assert event.send_calls == 1
    assert event.stop_calls == 0
    assert event.delivery_reservations == 0
    assert event.delivery_commits == 0


@pytest.mark.asyncio
async def test_consumed_route_plan_has_no_ordinary_delivery_authority(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keep a consumed Plan from reserving, committing, or stopping a reply."""

    event = _ResponseEvent()
    event.set_result(MessageEventResult(chain=[Plain("answer")]))
    event.set_extra(
        ROUTE_EXECUTION_PLAN_EXTRA_KEY,
        RouteExecutionPlan.create(
            intent_id="intent",
            route_kind="TEXT",
            selected_tier="STANDARD",
            selected_provider_id="provider",
            provider_protocol="CONFIGURED",
            execution_mode="PROVIDER_REPLY",
        ).transition(RoutePlanState.CONSUMED),
    )
    monkeypatch.setattr(respond_stage_module, "call_event_hook", _no_hook)

    await _stage().process(event)

    assert event.send_calls == 1
    assert event.stop_calls == 0
    assert event.delivery_reservations == 0
    assert event.delivery_commits == 0


def test_route_plan_no_longer_disables_segmented_replies() -> None:
    """Keep Route Plan metadata from changing native segmentation decisions."""

    event = _ResponseEvent()
    event.set_result(MessageEventResult(chain=[Plain("answer")]))
    event.set_extra(
        ROUTE_EXECUTION_PLAN_EXTRA_KEY,
        RouteExecutionPlan.create(
            intent_id="intent",
            route_kind="TEXT",
            selected_tier="STANDARD",
            selected_provider_id="provider",
            provider_protocol="CONFIGURED",
            execution_mode="PROVIDER_REPLY",
        ),
    )
    stage = _stage()
    stage.enable_seg = True

    assert stage.is_seg_reply_required(event) is True


@pytest.mark.asyncio
async def test_result_hash_prevents_a_second_ordinary_send(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Confirm the existing native duplicate-response observation remains active."""

    event = _ResponseEvent()
    monkeypatch.setattr(respond_stage_module, "call_event_hook", _no_hook)
    event.set_result(MessageEventResult(chain=[Plain("answer")]))
    await _stage().process(event)
    event.set_result(MessageEventResult(chain=[Plain("answer")]))
    await _stage().process(event)

    assert event.send_calls == 1


@pytest.mark.asyncio
async def test_router_command_retains_its_separate_stop_and_result_path() -> None:
    """Verify an explicit Router command remains separate from normal replies."""

    class CommandEvent:
        """Minimal event accepted by the real Router help command."""

        def __init__(self) -> None:
            self.stop_calls = 0

        def stop_event(self) -> None:
            """Record command-specific pipeline termination."""

            self.stop_calls += 1

        def plain_result(self, text: str) -> MessageEventResult:
            """Build the command result in the same shape used by the handler."""

            return MessageEventResult(chain=[Plain(text)])

    event = CommandEvent()
    results = [
        result
        async for result in SemanticRouterPlugin.help(None, event)  # type: ignore[arg-type]
    ]

    assert event.stop_calls == 1
    assert len(results) == 1
