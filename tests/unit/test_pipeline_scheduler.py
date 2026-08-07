"""B1 ingress contracts for the real PipelineScheduler execution loop."""

from __future__ import annotations

import pytest

from astrbot.core.pipeline.scheduler import PipelineScheduler


class _Event:
    """Minimal event implementing the scheduler lifecycle surface."""

    unified_msg_origin = "b1:pipeline:test"

    def __init__(self, *, stop_after_first: bool) -> None:
        self.stop_after_first = stop_after_first
        self.stopped = False
        self.cleanup_calls = 0

    def is_stopped(self) -> bool:
        """Report whether stage propagation has been stopped."""

        return self.stopped

    def stop_event(self) -> None:
        """Stop later pipeline stages."""

        self.stopped = True

    def cleanup_temporary_local_files(self) -> None:
        """Record scheduler cleanup."""

        self.cleanup_calls += 1


@pytest.mark.asyncio
async def test_execute_runs_stages_in_order_and_stops_after_event_stop() -> None:
    """Real scheduler execution preserves order and terminal propagation."""

    calls: list[str] = []
    event = _Event(stop_after_first=True)

    class FirstStage:
        async def process(self, current_event):
            calls.append("first")
            if current_event.stop_after_first:
                current_event.stop_event()

    class SecondStage:
        async def process(self, _current_event):
            calls.append("second")

    scheduler = PipelineScheduler.__new__(PipelineScheduler)
    scheduler.stages = [FirstStage(), SecondStage()]

    await scheduler.execute(event)

    assert calls == ["first"]
    assert event.cleanup_calls == 1


@pytest.mark.asyncio
async def test_execute_reaches_all_stages_when_event_remains_active() -> None:
    """An ordinary active event reaches every scheduled stage."""

    calls: list[str] = []
    event = _Event(stop_after_first=False)

    class FirstStage:
        async def process(self, _current_event):
            calls.append("first")

    class SecondStage:
        async def process(self, _current_event):
            calls.append("second")

    scheduler = PipelineScheduler.__new__(PipelineScheduler)
    scheduler.stages = [FirstStage(), SecondStage()]

    await scheduler.execute(event)

    assert calls == ["first", "second"]
    assert event.cleanup_calls == 1
