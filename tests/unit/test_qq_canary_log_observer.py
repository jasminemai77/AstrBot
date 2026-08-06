"""Tests for incremental AstrBot canary log evidence parsing."""

import asyncio

import pytest

from scripts.qq_canary.log_observer import LogObserver, LogOffsets


def test_observer_reads_only_new_structured_lines(tmp_path) -> None:
    """Historical content is excluded while current fields are parsed."""
    stdout = tmp_path / "stdout.log"
    stderr = tmp_path / "stderr.log"
    stdout.write_text("canary_target_match=false\n", encoding="utf-8")
    stderr.write_text("", encoding="utf-8")
    observer = LogObserver(stdout, stderr)
    offsets = observer.snapshot()
    stdout.write_text(
        stdout.read_text(encoding="utf-8")
        + "core.event_bus [new] MessageType.FRIEND_MESSAGE canary_target_match=true route_kind=TEXT call_role=PRIMARY_REPLY selected_provider=apinebula_gemini selected_model=gemini-3.5-flash provider_protocol=OPENAI_COMPAT provider_call_started provider_call_succeeded=true tool_call_count=0 memory_write_count=0\n",
        encoding="utf-8",
    )
    evidence = observer.observe(offsets)
    assert evidence.onebot_inbound
    assert evidence.canary_target_match is True
    assert evidence.provider.call_role == "PRIMARY_REPLY"
    assert evidence.outbound.tool_call_count == 0


def test_prearmed_observer_backfills_event_written_before_tail_runs(tmp_path) -> None:
    """A post-watermark event is retained even before the live tail schedules."""

    async def run() -> None:
        stdout = tmp_path / "stdout.log"
        stderr = tmp_path / "stderr.log"
        stdout.write_text("old\n", encoding="utf-8")
        stderr.write_text("", encoding="utf-8")
        observer = LogObserver(stdout, stderr)
        session = await observer.prearm()
        stdout.write_text(
            "old\ncore.event_bus [new] MessageType.FRIEND_MESSAGE "
            "QQ-E2E-TRANSPORT-racefree\n",
            encoding="utf-8",
        )
        evidence = await observer.close_and_backfill(session, session.generation)
        result = observer.classify_transport_ping(evidence, "racefree", "no-match")
        assert result.astrbot_event_bus_received
        assert result.harness_inbound_detection
        assert "racefree" not in "\n".join(result.evidence_lines)

    asyncio.run(run())


def test_prearmed_generation_mismatch_is_rejected(tmp_path) -> None:
    """A stale observer generation cannot be finalized for a new send."""

    async def run() -> None:
        stdout = tmp_path / "stdout.log"
        stderr = tmp_path / "stderr.log"
        stdout.write_text("", encoding="utf-8")
        stderr.write_text("", encoding="utf-8")
        observer = LogObserver(stdout, stderr)
        session = await observer.prearm()
        with pytest.raises(RuntimeError):
            await observer.close_and_backfill(session, "other-generation")
        await observer.close_and_backfill(session, session.generation)

    asyncio.run(run())


def test_prearmed_observer_handles_stdout_rotation(tmp_path) -> None:
    """A replacement log is read from byte zero after the frozen watermark."""

    async def run() -> None:
        stdout = tmp_path / "stdout.log"
        stderr = tmp_path / "stderr.log"
        stdout.write_text("old\n", encoding="utf-8")
        stderr.write_text("", encoding="utf-8")
        observer = LogObserver(stdout, stderr)
        session = await observer.prearm()
        stdout.replace(tmp_path / "old-stdout.log")
        stdout.write_text(
            "core.event_bus [new] MessageType.FRIEND_MESSAGE "
            "QQ-E2E-TRANSPORT-rotated\n",
            encoding="utf-8",
        )
        evidence = await observer.close_and_backfill(session, session.generation)
        result = observer.classify_transport_ping(evidence, "rotated", "no-match")
        assert session.log_rotation_detected
        assert result.harness_inbound_detection

    asyncio.run(run())


def test_live_tail_and_backfill_deduplicate_utf8_content(tmp_path) -> None:
    """Live tail and final backfill retain UTF-8 content only once."""

    async def run() -> None:
        stdout = tmp_path / "stdout.log"
        stderr = tmp_path / "stderr.log"
        stdout.write_text("", encoding="utf-8")
        stderr.write_text("", encoding="utf-8")
        observer = LogObserver(stdout, stderr)
        session = await observer.prearm()
        stdout.write_bytes(
            b"core.event_bus [new] MessageType.FRIEND_MESSAGE "
            + "QQ-E2E-TRANSPORT-utf8\N{SNOWMAN}\n".encode()
        )
        await asyncio.sleep(0.1)
        evidence = await observer.close_and_backfill(session, session.generation)
        result = observer.classify_transport_ping(evidence, "utf8", "no-match")
        assert result.harness_inbound_detection
        assert len(evidence.lines) == 1

    asyncio.run(run())


def test_old_transport_run_does_not_match_new_run(tmp_path) -> None:
    """Correlation requires the current run marker rather than any Ping marker."""
    stdout = tmp_path / "stdout.log"
    stderr = tmp_path / "stderr.log"
    stdout.write_text(
        "core.event_bus [new] MessageType.FRIEND_MESSAGE QQ-E2E-TRANSPORT-oldrun\n",
        encoding="utf-8",
    )
    stderr.write_text("", encoding="utf-8")
    observer = LogObserver(stdout, stderr)
    evidence = observer.observe(LogOffsets(0, 0))
    result = observer.classify_transport_ping(evidence, "newrun", "no-match")
    assert not result.harness_inbound_detection


def test_observer_records_native_state_transitions(tmp_path) -> None:
    """The native route requires independent claim, dispatch, and consume logs."""

    stdout = tmp_path / "stdout.log"
    stderr = tmp_path / "stderr.log"
    stdout.write_text(
        "native_search_decision=true native_search_handler_entered=true "
        "native_search_event_claimed=true standard_pipeline_suppressed=true\n"
        "provider_call_canary_trace=true route_kind=NATIVE_SEARCH "
        "native_search_dispatch_started=true native_search_dispatch_completed=true "
        "native_search_event_consumed=true\n",
        encoding="utf-8",
    )
    stderr.write_text("", encoding="utf-8")
    evidence = LogObserver(stdout, stderr).observe(LogOffsets(0, 0))

    assert evidence.native_search.event_claimed is True
    assert evidence.native_search.dispatch_started is True
    assert evidence.native_search.dispatch_completed is True
    assert evidence.native_search.event_consumed is True
    assert evidence.native_search.standard_llm_dispatch is False
