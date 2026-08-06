"""Redacted in-memory evidence for rejected and future platform boundaries."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass


def _hash(value: str) -> str:
    """Return a non-reversible correlation hash without retaining raw values."""

    return hashlib.sha256(value.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class OutboundEvidence:
    """Redacted pre-platform evidence record with no target or message content."""

    operation_id_hash: str
    authorization_hash: str
    request_hash: str
    claim_hash: str
    runtime_execution_hash: str
    sender_attempt_hash: str
    platform_call_hash: str
    platform_result_hash: str
    terminal_receipt_hash: str
    decision: str
    platform_call_state: str


class OutboundEvidenceRecorder:
    """Record only evidence that is safe to retain before a platform boundary."""

    def shadow_denied(self, operation_id: str) -> OutboundEvidence:
        """Record a SHADOW denial without starting a platform call.

        Args:
            operation_id: Internal opaque operation identity.

        Returns:
            A redacted record proving no platform call started.
        """

        digest = _hash(operation_id)
        return OutboundEvidence(
            operation_id_hash=digest,
            authorization_hash=_hash(f"authorization:{digest}"),
            request_hash=_hash(f"request:{digest}"),
            claim_hash=_hash(f"claim:{digest}"),
            runtime_execution_hash=_hash(f"runtime:{digest}"),
            sender_attempt_hash=_hash(f"sender:{digest}"),
            platform_call_hash=_hash(f"platform-call:{digest}"),
            platform_result_hash=_hash(f"platform-result:{digest}"),
            terminal_receipt_hash=_hash(f"terminal:{digest}"),
            decision="DENIED_SHADOW",
            platform_call_state="PLATFORM_CALL_NOT_STARTED",
        )
