"""Incremental, redacted AstrBot log observer for QQ canary correlation."""

from __future__ import annotations

import asyncio
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO

from .models import AstrBotEvidence
from .redaction import redact_text, stable_hash

_TRANSPORT_MARKER = re.compile(r"QQ-E2E-TRANSPORT-([A-Za-z0-9_-]+)")


@dataclass(frozen=True)
class LogOffsets:
    """Offsets captured before a single canary message is sent."""

    stdout: int
    stderr: int


@dataclass(frozen=True)
class LogWatermark:
    """A byte-accurate identity and position for one open log file."""

    path: Path
    offset: int
    size: int
    modified_ns: int
    identity: tuple[int, int, int]


@dataclass
class PrearmedLogObserver:
    """A live observer armed before a message is permitted to be sent."""

    stdout: LogWatermark
    stderr: LogWatermark
    generation: str
    armed_at: str
    armed_monotonic: float
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task[None] | None = None
    stdout_handle: BinaryIO | None = None
    stderr_handle: BinaryIO | None = None
    chunks: list[bytes] = field(default_factory=list)
    log_rotation_detected: bool = False
    _stop: asyncio.Event = field(default_factory=asyncio.Event)

    @property
    def offsets(self) -> LogOffsets:
        """Return initial byte offsets retained for post-send backfill."""
        return LogOffsets(self.stdout.offset, self.stderr.offset)


@dataclass(frozen=True)
class InboundLogEvidence:
    """Redacted classification from a prearmed Transport Ping observation."""

    aiocqhttp_raw_event_received: bool
    astrbot_event_bus_received: bool
    harness_inbound_detection: bool
    evidence_lines: list[str]


class LogObserver:
    """Read only new AstrBot log material after a captured offset."""

    def __init__(self, stdout_log: Path, stderr_log: Path) -> None:
        """Initialize paths already validated by ``CanaryConfig``.

        Args:
            stdout_log: AstrBot standard-output log.
            stderr_log: AstrBot standard-error log.
        """
        self.stdout_log = stdout_log
        self.stderr_log = stderr_log

    def snapshot(self) -> LogOffsets:
        """Capture byte offsets before a message is sent.

        Returns:
            Current log sizes used as incremental read offsets.
        """
        return LogOffsets(
            self.stdout_log.stat().st_size, self.stderr_log.stat().st_size
        )

    async def prearm(self) -> PrearmedLogObserver:
        """Open both logs, freeze offsets, and start a live tail before sending.

        Returns:
            A generation-bound observer whose ``ready`` event is set only after
            both file handles are positioned at their pre-send offsets.
        """
        stdout_handle = self._open_log(self.stdout_log)
        stderr_handle = self._open_log(self.stderr_log)
        try:
            stdout_stat = os.fstat(stdout_handle.fileno())
            stderr_stat = os.fstat(stderr_handle.fileno())
            stdout = LogWatermark(
                self.stdout_log.resolve(),
                stdout_stat.st_size,
                stdout_stat.st_size,
                stdout_stat.st_mtime_ns,
                self._identity(stdout_stat),
            )
            stderr = LogWatermark(
                self.stderr_log.resolve(),
                stderr_stat.st_size,
                stderr_stat.st_size,
                stderr_stat.st_mtime_ns,
                self._identity(stderr_stat),
            )
            stdout_handle.seek(stdout.offset)
            stderr_handle.seek(stderr.offset)
            session = PrearmedLogObserver(
                stdout,
                stderr,
                uuid.uuid4().hex,
                datetime.now(UTC).isoformat(),
                time.monotonic(),
                stdout_handle=stdout_handle,
                stderr_handle=stderr_handle,
            )
            session.task = asyncio.create_task(self._tail(session))
            await asyncio.sleep(0)
            session.ready.set()
            return session
        except Exception:
            stdout_handle.close()
            stderr_handle.close()
            raise

    async def close_and_backfill(
        self, session: PrearmedLogObserver, expected_generation: str | None = None
    ) -> AstrBotEvidence:
        """Stop live tailing and parse the complete post-watermark log window.

        Args:
            session: The exact pre-send observer generation to finalize.
            expected_generation: Generation expected by the sending action.

        Returns:
            Parsed, redacted evidence from live tail plus a byte-offset backfill.

        Raises:
            RuntimeError: If the supplied observer generation was not armed here.
        """
        if (
            session.task is None
            or not session.ready.is_set()
            or (
                expected_generation is not None
                and expected_generation != session.generation
            )
        ):
            raise RuntimeError("observer generation is not ready")
        session._stop.set()
        await session.task
        self._read_available(session, "stdout")
        self._read_available(session, "stderr")
        backfill = self._read_backfill(session)
        try:
            evidence = AstrBotEvidence()
            seen: set[str] = set()
            for payload in [*session.chunks, *backfill]:
                for raw_line in payload.decode("utf-8", errors="replace").splitlines():
                    line = self._safe_line(raw_line.rstrip())
                    if line in seen:
                        continue
                    seen.add(line)
                    self._parse_line(evidence, line)
            return evidence
        finally:
            for handle in (session.stdout_handle, session.stderr_handle):
                if handle is not None:
                    handle.close()

    async def _tail(self, session: PrearmedLogObserver) -> None:
        """Continuously collect bytes while allowing a final deterministic backfill."""
        while not session._stop.is_set():
            self._read_available(session, "stdout")
            self._read_available(session, "stderr")
            try:
                await asyncio.wait_for(session._stop.wait(), timeout=0.05)
            except TimeoutError:
                pass

    @staticmethod
    def _identity(stat: os.stat_result) -> tuple[int, int, int]:
        """Build a stable-enough log identity, including Windows creation time."""
        return stat.st_dev, stat.st_ino, stat.st_ctime_ns

    def _read_available(self, session: PrearmedLogObserver, stream: str) -> None:
        """Read newly appended bytes and seamlessly switch after log rotation."""
        handle = session.stdout_handle if stream == "stdout" else session.stderr_handle
        watermark = session.stdout if stream == "stdout" else session.stderr
        path = watermark.path
        if handle is None:
            return
        payload = handle.read()
        if payload:
            session.chunks.append(payload)
        try:
            current = path.stat()
        except OSError:
            return
        changed = (
            self._identity(current) != watermark.identity
            or current.st_size < handle.tell()
        )
        if not changed:
            return
        payload = handle.read()
        if payload:
            session.chunks.append(payload)
        handle.close()
        replacement = self._open_log(path)
        replacement.seek(0)
        if stream == "stdout":
            session.stdout_handle = replacement
        else:
            session.stderr_handle = replacement
        session.log_rotation_detected = True

    def _read_backfill(self, session: PrearmedLogObserver) -> list[bytes]:
        """Read current files from frozen offsets, or whole replacements on rotation."""
        results: list[bytes] = []
        for watermark in (session.stdout, session.stderr):
            try:
                current = watermark.path.stat()
                start = (
                    watermark.offset
                    if self._identity(current) == watermark.identity
                    and current.st_size >= watermark.offset
                    else 0
                )
                if start == 0 and self._identity(current) != watermark.identity:
                    session.log_rotation_detected = True
                with self._open_log(watermark.path) as handle:
                    handle.seek(start)
                    results.append(handle.read())
            except OSError:
                continue
        return results

    @staticmethod
    def _open_log(path: Path) -> BinaryIO:
        """Open a log read handle that permits Windows rename-based rotation.

        Args:
            path: Existing local log file to read.

        Returns:
            Binary file handle with delete sharing enabled on Windows.
        """
        if os.name != "nt":
            return path.open("rb")
        import ctypes
        import msvcrt

        handle = ctypes.windll.kernel32.CreateFileW(
            str(path),
            0x80000000,
            0x00000001 | 0x00000002 | 0x00000004,
            None,
            3,
            0x00000080,
            None,
        )
        if handle == -1:
            raise OSError(f"cannot open log: {path.name}")
        descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        return os.fdopen(descriptor, "rb")

    def observe(self, offsets: LogOffsets) -> AstrBotEvidence:
        """Parse new log lines into redacted evidence only.

        Args:
            offsets: Log positions captured before sending the test message.

        Returns:
            Correlated evidence from new standard-output and error lines.
        """
        evidence = AstrBotEvidence()
        for path, offset in (
            (self.stdout_log, offsets.stdout),
            (self.stderr_log, offsets.stderr),
        ):
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                handle.seek(offset)
                for raw_line in handle:
                    self._parse_line(evidence, self._safe_line(raw_line.rstrip()))
        return evidence

    def classify_transport_ping(
        self, evidence: AstrBotEvidence, transport_run_id: str, message_hash: str
    ) -> InboundLogEvidence:
        """Classify a prearmed Ping without retaining its plaintext in evidence.

        Args:
            evidence: Redacted evidence finalized from this observer generation.
            transport_run_id: Unique identifier generated for this single Ping.
            message_hash: SHA-256 identifier for the Ping plaintext.

        Returns:
            Layered inbound classification, with only redacted log evidence.
        """
        run_marker_hash = stable_hash(transport_run_id)
        correlated = [
            line
            for line in evidence.lines
            if run_marker_hash in line or message_hash in line
        ]
        adapter = any(
            "aiocqhttp" in line.lower()
            and ("private" in line.lower() or "message" in line.lower())
            for line in correlated
        )
        event_bus = any("core.event_bus [new]" in line for line in correlated)
        return InboundLogEvidence(
            adapter, event_bus, bool(correlated), correlated[-20:]
        )

    @staticmethod
    def _safe_line(raw_line: str) -> str:
        """Redact accounts, secrets, and complete Transport Ping plaintext.

        Args:
            raw_line: Untrusted line read from a local AstrBot log.

        Returns:
            Artifact-safe correlation line containing only a marker hash.
        """
        redacted = redact_text(raw_line)
        return _TRANSPORT_MARKER.sub(
            lambda match: f"QQ-E2E-TRANSPORT#{stable_hash(match.group(1))}", redacted
        )

    @staticmethod
    def _bool(line: str, field: str) -> bool | None:
        """Extract a boolean structured-log field from one line."""
        match = re.search(rf"\b{re.escape(field)}[=:\"]+\s*(true|false)\b", line, re.I)
        return None if match is None else match.group(1).lower() == "true"

    @staticmethod
    def _value(line: str, field: str) -> str | None:
        """Extract a simple field value from one structured log line."""
        match = re.search(rf"\b{re.escape(field)}[=:\"]+\s*([^\s,}}\"]+)", line)
        return match.group(1) if match else None

    def _parse_line(self, evidence: AstrBotEvidence, line: str) -> None:
        """Add recognized canary fields from a redacted log line."""
        markers = (
            "canary_",
            "provider_call",
            "native_search_",
            "semantic_router",
            "grounding_",
            "google_search",
            "anysearch",
            "browser_search",
            "platform_send",
            "DENIED_UNBOUND",
            "tool_call_count",
            "memory_write_count",
            "reply_card",
            "meme_manager",
            "MessageType.FRIEND_MESSAGE",
            "core.event_bus [new]",
            "aiocqhttp",
            "QQ-E2E-TRANSPORT",
        )
        if not any(marker.lower() in line.lower() for marker in markers):
            return
        evidence.lines.append(line)
        evidence.onebot_inbound = evidence.onebot_inbound or (
            "MessageType.FRIEND_MESSAGE" in line or "core.event_bus [new]" in line
        )
        for field_name, attr in (
            ("canary_target_match", "canary_target_match"),
            ("quote_reply", "quote_reply"),
            ("auxiliary_llm_called", "auxiliary_llm_called"),
        ):
            value = self._bool(line, field_name)
            if value is not None:
                setattr(
                    evidence if attr == "canary_target_match" else evidence.outbound,
                    attr,
                    value,
                )
        for field_name, attr in (
            ("route_kind", "route_kind"),
            ("event_identity_type", "identity_type"),
            ("event_identity_hash", "identity_hash"),
            ("canary_match_reason", "match_reason"),
        ):
            value = self._value(line, field_name)
            if value is not None:
                setattr(evidence, attr, value)
                if field_name == "route_kind":
                    evidence.native_search.route_kind = value
        provider = evidence.provider
        for field_name, attr in (
            ("call_role", "call_role"),
            ("selected_provider", "selected_provider"),
            ("selected_model", "selected_model"),
            ("provider_protocol", "provider_protocol"),
        ):
            value = self._value(line, field_name)
            if value is not None:
                setattr(provider, attr, value)
        if provider.call_role is not None:
            provider.call_role_logging = "AVAILABLE"
        provider.call_started = provider.call_started or "provider_call_started" in line
        provider.call_succeeded = (
            provider.call_succeeded or "provider_call_succeeded=true" in line
        )
        native = evidence.native_search
        for field_name, attr in (
            ("astrbot_function_tools_attached", "tools_attached"),
            ("google_search_requested", "google_search_requested"),
            ("grounding_metadata_present", "grounding_metadata_present"),
            ("grounding_chunks_present", "grounding_chunks_present"),
            ("grounding_citations_present", "grounding_citations_present"),
            ("anysearch_fallback_used", "anysearch_fallback_used"),
            ("browser_search_called", "browser_search_called"),
            ("native_search_decision", "decision_created"),
            ("native_search_handler_entered", "handler_entered"),
            ("native_search_event_claimed", "event_claimed"),
            ("native_search_dispatch_started", "dispatch_started"),
            ("native_search_dispatch_completed", "dispatch_completed"),
            ("native_search_event_consumed", "event_consumed"),
            ("standard_pipeline_suppressed", "standard_pipeline_suppressed"),
        ):
            value = self._bool(line, field_name)
            if value is not None:
                setattr(native, attr, value)
        if "provider_call_canary_trace=true" in line:
            route_kind = self._value(line, "route_kind")
            if route_kind == "LEGACY":
                native.standard_llm_dispatch = True
            elif route_kind == "NATIVE_SEARCH" and native.standard_llm_dispatch is None:
                native.standard_llm_dispatch = False
        fallback_count = self._value(line, "anysearch_fallback_call_count")
        if fallback_count and fallback_count.isdigit():
            native.anysearch_fallback_call_count = int(fallback_count)
        outbound = evidence.outbound
        outbound.platform_send_attempted = (
            outbound.platform_send_attempted or "platform_send_attempted" in line
        )
        outbound.platform_send_succeeded = (
            outbound.platform_send_succeeded or "platform_send_succeeded=true" in line
        )
        outbound.unbound_outbound_count += int(
            "DENIED_UNBOUND_USER_VISIBLE_OUTBOUND" in line
        )
        outbound.auxiliary_send_blocked += int("auxiliary_send_blocked" in line)
        outbound.duplicate_final_response += int(
            "duplicate final response" in line or "duplicate_final_response" in line
        )
        outbound.reply_card_rendered = (
            outbound.reply_card_rendered or "reply_card rendered" in line
        )
        outbound.meme_manager_entered = (
            outbound.meme_manager_entered or "meme_manager" in line
        )
        for field_name, attr in (
            ("tool_call_count", "tool_call_count"),
            ("memory_write_count", "memory_write_count"),
            ("image_count", "image_count"),
        ):
            value = self._value(line, field_name)
            if value and value.isdigit():
                setattr(outbound, attr, int(value))
