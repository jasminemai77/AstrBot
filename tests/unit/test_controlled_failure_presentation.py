"""Independent tests for controlled-failure presentation conversion."""

from __future__ import annotations

from dataclasses import replace

import pytest

from astrbot.core.agent.controlled_failure_presentation import (
    CONTROLLED_FAILURE_PRESENTATION_SOURCE,
    build_controlled_failure_presentation,
)
from astrbot.core.agent.route_execution_outcome import (
    RouteExecutionOutcome,
    RouteExecutionStatus,
)
from astrbot.core.agent.route_execution_plan import RouteExecutionPlan
from astrbot.core.message.components import Plain
from astrbot.core.message.message_event_result import EventResultType, ResultContentType


def _plan() -> RouteExecutionPlan:
    return RouteExecutionPlan.create(
        intent_id="intent-1",
        route_kind="CAPABILITY_QUERY",
        selected_tier="STANDARD",
        selected_provider_id="apinebula_gemini/gemini-3-flash",
        provider_protocol="OPENAI_COMPAT",
        execution_mode="REQUIRED_TOOL_THEN_REPLY",
        required_tool_name="search_capabilities",
        required_tool_mandatory=True,
        decision_generation=4,
    )


def _failure() -> RouteExecutionOutcome:
    return RouteExecutionOutcome.controlled_failure(
        _plan(),
        failure_code="REQUIRED_TOOL_UNAVAILABLE",
        failure_message="当前能力查询工具暂时不可用，请稍后重试。",
    )


def test_controlled_failure_becomes_plain_continue_payload() -> None:
    """The conversion has no terminal or user-visible diagnostic leakage."""

    outcome = _failure()

    payload = build_controlled_failure_presentation(outcome)

    assert payload.result.result_type is EventResultType.CONTINUE
    assert payload.result.result_content_type is ResultContentType.GENERAL_RESULT
    assert not payload.result.is_stopped()
    assert len(payload.presentation.chain.chain) == 1
    assert isinstance(payload.presentation.chain.chain[0], Plain)
    assert payload.presentation.chain.chain[0].text == outcome.failure_message
    assert outcome.plan_fingerprint not in payload.presentation.chain.get_plain_text()
    assert outcome.failure_code not in payload.presentation.chain.get_plain_text()


def test_controlled_failure_preserves_correlation_as_metadata_only() -> None:
    """Delivery can receive correlation while the plain reply remains safe."""

    outcome = _failure()

    payload = build_controlled_failure_presentation(outcome)

    assert (
        payload.presentation.source_plugin_id == CONTROLLED_FAILURE_PRESENTATION_SOURCE
    )
    assert payload.presentation.response_kind == "PLAIN"
    assert payload.presentation.metadata["plan_id"] == outcome.plan_id
    assert payload.presentation.metadata["plan_fingerprint"] == outcome.plan_fingerprint
    assert payload.presentation.metadata["intent_id"] == outcome.intent_id
    assert payload.presentation.metadata["decision_generation"] == 4
    assert payload.presentation.metadata["fallback_policy"] == "NONE"
    assert payload.presentation.metadata["native_search_fallback"] is False
    assert payload.presentation.metadata["deep_model_fallback"] is False


@pytest.mark.parametrize(
    "outcome",
    [
        RouteExecutionOutcome.rejected(
            _plan(), failure_code="REJECTED", failure_message="Split the request."
        ),
        RouteExecutionOutcome.success(_plan()),
    ],
)
def test_only_controlled_failure_can_use_converter(
    outcome: RouteExecutionOutcome,
) -> None:
    """Other outcome statuses cannot enter the controlled-failure path."""

    with pytest.raises(ValueError, match="CONTROLLED_FAILURE_OUTCOME_REQUIRED"):
        build_controlled_failure_presentation(outcome)


def test_delivery_is_required_for_controlled_failure_payload() -> None:
    """A contradictory failure cannot be converted into an unowned reply."""

    outcome = replace(_failure(), delivery_required=False)
    assert outcome.execution_status is RouteExecutionStatus.CONTROLLED_FAILURE

    with pytest.raises(ValueError, match="CONTROLLED_FAILURE_DELIVERY_REQUIRED"):
        build_controlled_failure_presentation(outcome)
