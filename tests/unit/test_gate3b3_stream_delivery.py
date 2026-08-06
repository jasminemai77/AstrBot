"""Focused Gate 3B3 pure SHADOW stream boundary tests."""

from __future__ import annotations

from astrbot.core.agent.claim_context import (
    ClaimContext,
    ClaimType,
    CompletionDecisionSnapshot,
    DeliveryCandidate,
    DeliverySurface,
    ObserverStatus,
    RunIdentitySnapshot,
)
from astrbot.core.agent.stream_delivery import (
    StreamChunkRequest,
    StreamChunkResultStatus,
    StreamDeliveryLedger,
    StreamIdentity,
    StreamLifecycleStatus,
    cancel_stream,
    complete_stream,
    execute_stream_chunk,
    fail_stream,
    stream_chunk_safe_hash,
)
from astrbot.core.agent.terminal_delivery import (
    TerminalDeliveryComponent,
    component_content_digest,
)


def _request(
    sequence: int = 0,
    *,
    payload: str = "chunk",
    run: str = "run",
    stream: str = "stream",
    target: str = "target",
    claim_type: ClaimType = ClaimType.SAFE_NON_EXECUTIONAL,
) -> StreamChunkRequest:
    identity = RunIdentitySnapshot("trace", run, "runtime", "binding")
    context = ClaimContext(
        1,
        identity,
        CompletionDecisionSnapshot("SATISFIED", "safe", ""),
        False,
        ("text",),
        (),
        1,
    )
    candidate = DeliveryCandidate(
        "candidate",
        "binding",
        identity,
        DeliverySurface.STREAMING_DELTA,
        (claim_type,),
        component_content_digest(payload),
        sequence,
        None,
        1,
        True,
        True,
        True,
        "post_completion",
        ObserverStatus.MATCHED,
    )
    return StreamChunkRequest(
        StreamIdentity("runtime", run, "trace", "input", target, stream),
        context,
        candidate,
        sequence,
        (TerminalDeliveryComponent("text", component_content_digest(payload)),),
    )


def test_chunk_confirmation_does_not_complete_stream() -> None:
    ledger = StreamDeliveryLedger()
    result = execute_stream_chunk(_request(), ledger)

    assert result.status is StreamChunkResultStatus.ACCEPTED
    assert result.lifecycle is StreamLifecycleStatus.ACTIVE


def test_completion_has_independent_lifecycle_receipt() -> None:
    request = _request()
    ledger = StreamDeliveryLedger()
    execute_stream_chunk(request, ledger)

    result = complete_stream(request.identity, ledger)

    assert result.status is StreamChunkResultStatus.COMPLETED
    assert result.receipt is not None
    assert result.receipt.sequence is None
    assert ledger.lifecycle[request.identity] is StreamLifecycleStatus.COMPLETED


def test_sequence_starts_at_zero_and_must_be_contiguous() -> None:
    ledger = StreamDeliveryLedger()
    gap = execute_stream_chunk(_request(1), ledger)
    first = execute_stream_chunk(_request(0), ledger)
    second = execute_stream_chunk(_request(1), ledger)

    assert gap.status is StreamChunkResultStatus.REJECTED
    assert first.status is StreamChunkResultStatus.ACCEPTED
    assert second.status is StreamChunkResultStatus.ACCEPTED


def test_confirmed_identical_chunk_deduplicates_but_conflict_fails() -> None:
    ledger = StreamDeliveryLedger()
    execute_stream_chunk(_request(), ledger)

    duplicate = execute_stream_chunk(_request(), ledger)
    conflict = execute_stream_chunk(_request(payload="other"), ledger)

    assert duplicate.status is StreamChunkResultStatus.DEDUPLICATED
    assert conflict.status is StreamChunkResultStatus.REJECTED
    assert conflict.lifecycle is StreamLifecycleStatus.FAILED


def test_cancel_blocks_later_chunks_and_cannot_complete() -> None:
    request = _request()
    ledger = StreamDeliveryLedger()
    cancel_stream(request.identity, ledger)

    later = execute_stream_chunk(request, ledger)
    completed = complete_stream(request.identity, ledger)

    assert later.status is StreamChunkResultStatus.CANCELLED
    assert completed.status is StreamChunkResultStatus.CANCELLED


def test_controller_failure_never_becomes_completion() -> None:
    request = _request()
    ledger = StreamDeliveryLedger()
    execute_stream_chunk(request, ledger)

    failed = fail_stream(request.identity, ledger)
    completed = complete_stream(request.identity, ledger)

    assert failed.lifecycle is StreamLifecycleStatus.FAILED
    assert completed.status is StreamChunkResultStatus.REJECTED


def test_stream_identity_prevents_cross_run_target_and_stream_dedupe() -> None:
    ledger = StreamDeliveryLedger()
    execute_stream_chunk(_request(), ledger)

    assert (
        execute_stream_chunk(_request(run="other"), ledger).status
        is StreamChunkResultStatus.ACCEPTED
    )
    assert (
        execute_stream_chunk(_request(target="other"), ledger).status
        is StreamChunkResultStatus.ACCEPTED
    )
    assert (
        execute_stream_chunk(_request(stream="other"), ledger).status
        is StreamChunkResultStatus.ACCEPTED
    )


def test_hash_is_deterministic_redacted_and_sequence_bound() -> None:
    first = _request(0, payload="signed-url-token")
    same = _request(0, payload="signed-url-token")
    next_chunk = _request(1, payload="signed-url-token")

    assert stream_chunk_safe_hash(first) == stream_chunk_safe_hash(same)
    assert stream_chunk_safe_hash(first) != stream_chunk_safe_hash(next_chunk)
    assert "signed-url-token" not in repr(first)


def test_guard_rejection_is_not_executed() -> None:
    result = execute_stream_chunk(
        _request(claim_type=ClaimType.MESSAGE_SENT), StreamDeliveryLedger()
    )

    assert result.status is StreamChunkResultStatus.NOT_EXECUTED


def test_unsupported_chunk_is_explicitly_out_of_scope() -> None:
    request = _request()
    unsupported = StreamChunkRequest(
        request.identity,
        request.context,
        request.candidate,
        0,
        request.components,
        unsupported=True,
    )

    assert (
        execute_stream_chunk(unsupported, StreamDeliveryLedger()).status
        is StreamChunkResultStatus.OUT_OF_SCOPE
    )


def test_completed_stream_rejects_later_chunk() -> None:
    request = _request()
    ledger = StreamDeliveryLedger()
    execute_stream_chunk(request, ledger)
    complete_stream(request.identity, ledger)

    assert (
        execute_stream_chunk(_request(1), ledger).status
        is StreamChunkResultStatus.COMPLETED
    )
