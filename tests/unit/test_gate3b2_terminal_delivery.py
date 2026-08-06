"""Focused Gate 3B2 tests for the pure SHADOW terminal-delivery boundary."""

from __future__ import annotations

import asyncio

import pytest

from astrbot.core.agent.claim_context import (
    ClaimContext,
    ClaimType,
    CompletionDecisionSnapshot,
    DeliveryCandidate,
    DeliverySurface,
    ObserverStatus,
    RunIdentitySnapshot,
)
from astrbot.core.agent.terminal_delivery import (
    DeliveryBoundaryOutcome,
    DeliveryReceiptStatus,
    TerminalDeliveryComponent,
    TerminalDeliveryLedger,
    TerminalDeliveryRequest,
    TerminalDeliveryResultStatus,
    component_content_digest,
    execute_terminal_delivery,
    terminal_delivery_key,
    terminal_delivery_safe_hash,
)


def _request(
    *,
    run: str = "run-1",
    target: str = "target-1",
    payload: str = "answer",
    claim_type: ClaimType = ClaimType.SAFE_NON_EXECUTIONAL,
    unsupported: bool = False,
) -> TerminalDeliveryRequest:
    identity = RunIdentitySnapshot("trace-1", run, "runtime-1", "binding-1")
    context = ClaimContext(
        schema_version=1,
        identity=identity,
        completion=CompletionDecisionSnapshot("SATISFIED", "safe", ""),
        tool_required=False,
        input_modalities=("text",),
        image_input_ids=(),
        created_sequence=1,
    )
    candidate = DeliveryCandidate(
        candidate_id="candidate-1",
        event_binding_id="binding-1",
        identity=identity,
        surface=DeliverySurface.TERMINAL_RESPONSE,
        claim_types=(claim_type,),
        payload_digest=component_content_digest(payload),
        segment_index=None,
        segment_count=None,
        created_sequence=1,
        identity_complete=True,
        identity_matches=True,
        completion_published=True,
        completion_phase="post_completion",
        observer_status=ObserverStatus.MATCHED,
    )
    return TerminalDeliveryRequest(
        candidate=candidate,
        context=context,
        input_id="input-1",
        target=target,
        components=(
            TerminalDeliveryComponent("text", component_content_digest(payload)),
        ),
        unsupported=unsupported,
    )


async def _confirmed(_attempt) -> DeliveryBoundaryOutcome:
    return DeliveryBoundaryOutcome(DeliveryReceiptStatus.CONFIRMED)


@pytest.mark.asyncio
async def test_confirmed_delivery_is_deduplicated_only_after_confirmation() -> None:
    ledger = TerminalDeliveryLedger()
    request = _request()

    first = await execute_terminal_delivery(request, ledger, _confirmed)
    second = await execute_terminal_delivery(request, ledger, _confirmed)

    assert first.status is TerminalDeliveryResultStatus.CONFIRMED
    assert first.receipts[0].status is DeliveryReceiptStatus.SEND_ATTEMPTED
    assert first.receipts[-1].status is DeliveryReceiptStatus.CONFIRMED
    assert second.status is TerminalDeliveryResultStatus.DEDUPLICATED


@pytest.mark.asyncio
async def test_attempted_unknown_and_failed_results_do_not_block_retry() -> None:
    request = _request()
    ledger = TerminalDeliveryLedger()

    unknown = await execute_terminal_delivery(request, ledger)

    async def failed(_attempt) -> DeliveryBoundaryOutcome:
        return DeliveryBoundaryOutcome(DeliveryReceiptStatus.FAILED)

    failed_result = await execute_terminal_delivery(request, ledger, failed)
    confirmed = await execute_terminal_delivery(request, ledger, _confirmed)

    assert unknown.status is TerminalDeliveryResultStatus.UNKNOWN
    assert unknown.receipts[0].status is DeliveryReceiptStatus.SEND_ATTEMPTED
    assert failed_result.status is TerminalDeliveryResultStatus.FAILED
    assert confirmed.status is TerminalDeliveryResultStatus.CONFIRMED


@pytest.mark.asyncio
async def test_partial_retry_only_attempts_unconfirmed_components() -> None:
    request = TerminalDeliveryRequest(
        candidate=_request().candidate,
        context=_request().context,
        input_id="input-1",
        target="target-1",
        components=(
            TerminalDeliveryComponent("text", component_content_digest("one")),
            TerminalDeliveryComponent("text", component_content_digest("two")),
        ),
    )
    ledger = TerminalDeliveryLedger()

    async def partial(_attempt) -> DeliveryBoundaryOutcome:
        return DeliveryBoundaryOutcome(DeliveryReceiptStatus.PARTIAL, (0,))

    first = await execute_terminal_delivery(request, ledger, partial)
    attempted: list[tuple[int, ...]] = []

    async def retry(attempt) -> DeliveryBoundaryOutcome:
        attempted.append(attempt.component_indexes)
        return DeliveryBoundaryOutcome(DeliveryReceiptStatus.CONFIRMED)

    second = await execute_terminal_delivery(request, ledger, retry)

    assert first.status is TerminalDeliveryResultStatus.PARTIAL
    assert second.status is TerminalDeliveryResultStatus.CONFIRMED
    assert attempted == [(1,)]


@pytest.mark.asyncio
async def test_same_run_key_requires_run_target_and_payload() -> None:
    ledger = TerminalDeliveryLedger()
    request = _request()
    await execute_terminal_delivery(request, ledger, _confirmed)

    different_run = await execute_terminal_delivery(
        _request(run="run-2"), ledger, _confirmed
    )
    different_target = await execute_terminal_delivery(
        _request(target="target-2"), ledger, _confirmed
    )
    different_payload = await execute_terminal_delivery(
        _request(payload="other"), ledger, _confirmed
    )

    assert all(
        result.status is TerminalDeliveryResultStatus.CONFIRMED
        for result in (different_run, different_target, different_payload)
    )


def test_safe_hash_is_stable_redacted_and_canonical() -> None:
    request = _request(payload="sensitive-token")
    duplicate = _request(payload="sensitive-token")
    changed = _request(payload="changed")

    digest = terminal_delivery_safe_hash(request)

    assert digest == terminal_delivery_safe_hash(duplicate)
    assert digest != terminal_delivery_safe_hash(changed)
    assert "sensitive-token" not in repr(terminal_delivery_key(request))
    assert "sensitive-token" not in repr(request.components)


@pytest.mark.asyncio
async def test_platform_id_and_legacy_markers_cannot_establish_confirmation() -> None:
    async def ambiguous(_attempt) -> DeliveryBoundaryOutcome:
        return DeliveryBoundaryOutcome(
            DeliveryReceiptStatus.UNKNOWN,
            platform_message_ids=("platform-message-id",),
        )

    result = await execute_terminal_delivery(
        _request(), TerminalDeliveryLedger(), ambiguous
    )

    assert result.status is TerminalDeliveryResultStatus.UNKNOWN
    assert result.receipts[-1].status is DeliveryReceiptStatus.UNKNOWN


@pytest.mark.asyncio
async def test_exception_unknown_partial_and_out_of_scope_are_structured() -> None:
    async def raises(_attempt) -> DeliveryBoundaryOutcome:
        raise RuntimeError("fake adapter failure")

    failed = await execute_terminal_delivery(
        _request(), TerminalDeliveryLedger(), raises
    )
    malformed = await execute_terminal_delivery(
        _request(),
        TerminalDeliveryLedger(),
        lambda _attempt: asyncio.sleep(0, result=None),
    )
    out_of_scope = await execute_terminal_delivery(
        _request(unsupported=True), TerminalDeliveryLedger(), _confirmed
    )

    assert failed.status is TerminalDeliveryResultStatus.FAILED
    assert malformed.status is TerminalDeliveryResultStatus.UNKNOWN
    assert out_of_scope.status is TerminalDeliveryResultStatus.NOT_EXECUTED_OUT_OF_SCOPE


@pytest.mark.asyncio
async def test_claimguard_rejection_never_calls_fake_adapter() -> None:
    called = False

    async def adapter(_attempt) -> DeliveryBoundaryOutcome:
        nonlocal called
        called = True
        return DeliveryBoundaryOutcome(DeliveryReceiptStatus.CONFIRMED)

    result = await execute_terminal_delivery(
        _request(claim_type=ClaimType.MESSAGE_SENT), TerminalDeliveryLedger(), adapter
    )

    assert result.status is TerminalDeliveryResultStatus.NOT_EXECUTED
    assert called is False


@pytest.mark.asyncio
async def test_results_and_inputs_are_immutable_and_shadow_only() -> None:
    request = _request()
    before = request.components
    result = await execute_terminal_delivery(request, TerminalDeliveryLedger())

    assert request.components == before
    assert result.status is TerminalDeliveryResultStatus.UNKNOWN
    with pytest.raises(AttributeError):
        request.target = "changed"  # type: ignore[misc]
