"""Data models for the real QQ canary harness."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any


class Status(StrEnum):
    """Assertion states emitted by the harness."""

    PASS = "PASS"
    FAIL = "FAIL"
    NOT_RUN = "NOT_RUN"
    NOT_AVAILABLE = "NOT_AVAILABLE"


@dataclass(frozen=True)
class CanaryCase:
    """A single real QQ test case."""

    name: str
    message: str
    timeout_seconds: int


@dataclass(frozen=True)
class OneBotSendResult:
    """Redacted result of a OneBot send action."""

    success: bool
    message_id_hash: str | None = None
    completed_at: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class OneBotReplyEvent:
    """A filtered reply event received from the independent test QQ."""

    sender_hash: str
    received_at: str
    text: str
    text_hash: str
    image_count: int
    quote_reply: bool


@dataclass
class ProviderEvidence:
    """Provider-selection facts parsed from incremental AstrBot logs."""

    call_role: str | None = None
    selected_provider: str | None = None
    selected_model: str | None = None
    provider_protocol: str | None = None
    call_started: bool = False
    call_succeeded: bool = False
    call_role_logging: str = "NOT_AVAILABLE"


@dataclass
class NativeSearchEvidence:
    """Native-search facts parsed from incremental AstrBot logs."""

    route_kind: str | None = None
    tools_attached: bool | None = None
    google_search_requested: bool | None = None
    grounding_metadata_present: bool | None = None
    grounding_chunks_present: bool | None = None
    grounding_citations_present: bool | None = None
    anysearch_fallback_used: bool | None = None
    anysearch_fallback_call_count: int = 0
    browser_search_called: bool | None = None
    decision_created: bool | None = None
    handler_entered: bool | None = None
    event_claimed: bool | None = None
    dispatch_started: bool | None = None
    dispatch_completed: bool | None = None
    event_consumed: bool | None = None
    standard_pipeline_suppressed: bool | None = None
    standard_llm_dispatch: bool | None = None


@dataclass
class OutboundEvidence:
    """Outbound safety facts parsed from incremental AstrBot logs."""

    platform_send_attempted: bool = False
    platform_send_succeeded: bool = False
    unbound_outbound_count: int = 0
    auxiliary_send_blocked: int = 0
    duplicate_final_response: int = 0
    reply_card_rendered: bool = False
    meme_manager_entered: bool = False
    quote_reply: bool | None = None
    image_count: int | None = None
    tool_call_count: int | None = None
    memory_write_count: int | None = None
    auxiliary_llm_called: bool | None = None


@dataclass
class AstrBotEvidence:
    """All redacted, correlated facts observed for a canary message."""

    lines: list[str] = field(default_factory=list)
    onebot_inbound: bool = False
    canary_target_match: bool | None = None
    identity_type: str | None = None
    identity_hash: str | None = None
    match_reason: str | None = None
    route_kind: str | None = None
    provider: ProviderEvidence = field(default_factory=ProviderEvidence)
    native_search: NativeSearchEvidence = field(default_factory=NativeSearchEvidence)
    outbound: OutboundEvidence = field(default_factory=OutboundEvidence)


@dataclass(frozen=True)
class AssertionResult:
    """A single requirement check with redacted supporting evidence."""

    name: str
    status: Status
    expected: str
    actual_redacted: str
    evidence_lines: list[str] = field(default_factory=list)
    failure_boundary: str | None = None


@dataclass(frozen=True)
class DiagnosisResult:
    """Earliest failure classification for a run."""

    first_failure_boundary: str | None
    secondary_failures: list[str]


@dataclass
class CanaryRun:
    """Runtime metadata retained for one harness invocation."""

    run_id: str
    suite: str
    started_at: str
    stdout_offset: int = 0
    stderr_offset: int = 0


@dataclass
class CanaryReport:
    """Serializable final result for one canary invocation."""

    run: CanaryRun
    assertions: list[AssertionResult]
    diagnosis: DiagnosisResult
    text_canary: Status = Status.NOT_RUN
    native_search_canary: Status = Status.NOT_RUN
    precheck: Status = Status.NOT_RUN
    duration_seconds: float = 0.0
    secret_redaction: Status = Status.PASS

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-safe report without non-redacted source data.

        Returns:
            A report representation suitable for ``result.json``.
        """
        result = asdict(self)
        result["run"] = asdict(self.run)
        result["assertions"] = [asdict(item) for item in self.assertions]
        result["precheck"] = self.precheck.value
        result["text_canary"] = self.text_canary.value
        result["native_search_canary"] = self.native_search_canary.value
        result["secret_redaction"] = self.secret_redaction.value
        result["first_failure_boundary"] = self.diagnosis.first_failure_boundary
        result["secondary_failures"] = self.diagnosis.secondary_failures
        result["status"] = (
            "PASS"
            if self.diagnosis.first_failure_boundary is None
            else "REPAIR_REQUIRED"
        )
        return result
