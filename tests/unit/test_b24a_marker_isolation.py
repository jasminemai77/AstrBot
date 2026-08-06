"""B2.4a coverage for ordinary-reply marker ownership and consumption."""

import asyncio
import hashlib

import pytest

from astrbot.core.platform.astr_message_event import (
    consume_ordinary_native_reply_outbound,
    is_ordinary_native_reply_outbound,
    ordinary_native_reply_outbound_scope,
)


class _Event:
    """Minimal event surface required by the private marker scope."""

    def __init__(self, correlation_id: str) -> None:
        self.event_correlation_id = correlation_id


def _event_hash(event: _Event) -> str:
    return hashlib.sha256(event.event_correlation_id.encode("utf-8")).hexdigest()[:16]


@pytest.mark.asyncio
async def test_create_task_inherits_value_but_cannot_use_parent_marker() -> None:
    """A child task must fail the owner-task check even when ContextVar is inherited."""
    event = _Event("b24a-create-task")
    child_result: list[bool] = []

    async def child() -> None:
        child_result.append(is_ordinary_native_reply_outbound())
        child_result.append(consume_ordinary_native_reply_outbound(_event_hash(event)))

    with ordinary_native_reply_outbound_scope(event):
        assert is_ordinary_native_reply_outbound() is True
        task = asyncio.create_task(child())
        await task
        assert is_ordinary_native_reply_outbound() is True

    assert child_result == [False, False]
    assert is_ordinary_native_reply_outbound() is False


@pytest.mark.asyncio
async def test_task_group_children_cannot_consume_parent_marker() -> None:
    """TaskGroup children remain unable to authorize ordinary outbound sends."""
    event = _Event("b24a-task-group")
    results: list[tuple[bool, bool]] = []

    async def child() -> None:
        results.append(
            (
                is_ordinary_native_reply_outbound(),
                consume_ordinary_native_reply_outbound(_event_hash(event)),
            )
        )

    with ordinary_native_reply_outbound_scope(event):
        async with asyncio.TaskGroup() as group:
            group.create_task(child())
            group.create_task(child())

    assert results == [(False, False), (False, False)]


@pytest.mark.asyncio
async def test_marker_is_one_shot_and_scope_cleanup_survives_failure() -> None:
    """Successful consume, errors, and cancellation must all clean up authority."""
    event = _Event("b24a-one-shot")
    with ordinary_native_reply_outbound_scope(event):
        assert consume_ordinary_native_reply_outbound(_event_hash(event)) is True
        assert consume_ordinary_native_reply_outbound(_event_hash(event)) is False
        assert is_ordinary_native_reply_outbound() is False

    assert is_ordinary_native_reply_outbound() is False

    with pytest.raises(RuntimeError):
        with ordinary_native_reply_outbound_scope(event):
            raise RuntimeError("synthetic adapter failure")
    assert is_ordinary_native_reply_outbound() is False


@pytest.mark.asyncio
async def test_concurrent_parent_scopes_are_isolated_and_event_bound() -> None:
    """Concurrent ordinary replies cannot consume one another's marker."""
    barrier = asyncio.Barrier(2)
    outcomes: list[bool] = []

    async def sender(name: str) -> None:
        event = _Event(f"b24a-concurrent-{name}")
        with ordinary_native_reply_outbound_scope(event):
            await barrier.wait()
            outcomes.append(consume_ordinary_native_reply_outbound(_event_hash(event)))
            assert is_ordinary_native_reply_outbound() is False

    await asyncio.gather(sender("a"), sender("b"))
    assert sorted(outcomes) == [True, True]


@pytest.mark.asyncio
async def test_wrong_event_hash_cannot_consume_marker() -> None:
    """A marker is bound to the active event correlation hash."""
    event = _Event("b24a-event-bound")
    other = _Event("b24a-other-event")
    with ordinary_native_reply_outbound_scope(event):
        assert consume_ordinary_native_reply_outbound(_event_hash(other)) is False
        assert is_ordinary_native_reply_outbound() is True
        assert consume_ordinary_native_reply_outbound(_event_hash(event)) is True
