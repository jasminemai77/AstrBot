"""Convert controlled route failures into ordinary presentation payloads.

This is deliberately a presentation-only adapter.  It creates no response
bundle, does not invoke an outbound sender, and never changes an event's
terminal state.  The existing Respond/Bundle authority owns those operations.
"""

from __future__ import annotations

from dataclasses import dataclass

from astrbot.core.message.components import Plain
from astrbot.core.message.message_event_result import (
    EventResultType,
    MessageChain,
    MessageEventResult,
    ResultContentType,
)
from astrbot.core.star.presentation import PresentationResult

from .route_execution_outcome import (
    RouteExecutionOutcome,
    RouteExecutionStatus,
)

CONTROLLED_FAILURE_PRESENTATION_SOURCE = "route_execution_controlled_failure"


@dataclass(frozen=True, slots=True)
class ControlledFailurePresentationPayload:
    """Presentation payload handed to the normal response delivery boundary.

    Args:
        presentation: Plain, non-rendered presentation with trace-only metadata.
        result: Continue-propagating legacy result for the Respond stage.
    """

    presentation: PresentationResult
    result: MessageEventResult


def build_controlled_failure_presentation(
    outcome: RouteExecutionOutcome,
) -> ControlledFailurePresentationPayload:
    """Make a plain response payload for one controlled route failure.

    The failure text is the sole user-visible value. Correlation values remain
    in ``PresentationResult.metadata`` so they propagate to delivery without
    exposing a plan fingerprint or internal code in the message body.

    Args:
        outcome: Frozen controlled failure produced before presentation.

    Returns:
        A non-terminal payload for the existing Respond/Bundle path.

    Raises:
        ValueError: If the outcome is not a deliverable controlled failure.
    """

    if outcome.execution_status is not RouteExecutionStatus.CONTROLLED_FAILURE:
        raise ValueError("CONTROLLED_FAILURE_OUTCOME_REQUIRED")
    if not outcome.user_visible_reply_required or not outcome.delivery_required:
        raise ValueError("CONTROLLED_FAILURE_DELIVERY_REQUIRED")
    message = outcome.failure_message.strip()
    if not message:
        raise ValueError("CONTROLLED_FAILURE_MESSAGE_REQUIRED")

    chain = MessageChain([Plain(message)])
    metadata = {
        **outcome.correlation_metadata(),
        "failure_code": outcome.failure_code,
        "fallback_policy": "NONE",
        "native_search_fallback": False,
        "deep_model_fallback": False,
    }
    presentation = PresentationResult(
        chain=chain,
        response_kind="PLAIN",
        source_plugin_id=CONTROLLED_FAILURE_PRESENTATION_SOURCE,
        renderer_attempted=False,
        renderer_succeeded=False,
        fallback_used=False,
        metadata=metadata,
    )
    result = MessageEventResult(
        chain=list(chain.chain),
        result_type=EventResultType.CONTINUE,
        result_content_type=ResultContentType.GENERAL_RESULT,
    )
    return ControlledFailurePresentationPayload(
        presentation=presentation,
        result=result,
    )
