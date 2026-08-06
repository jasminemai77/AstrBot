"""Stable first-failure diagnosis for QQ canary results."""

from __future__ import annotations

from .models import AssertionResult, DiagnosisResult, Status

_ORDER = [
    "PRECHECK_FAILURE",
    "PEER_HTTP_UNREACHABLE",
    "PEER_WEBSOCKET_UNREACHABLE",
    "PEER_LOGIN_ACCOUNT_MISMATCH",
    "BOT_AND_TEST_ACCOUNT_EQUAL",
    "ASTRBOT_LOG_UNREADABLE",
    "SEND_ACTION_FAILED",
    "INBOUND_TIMEOUT",
    "IDENTITY_MISMATCH",
    "ROUTER_MISMATCH",
    "PRIMARY_PROVIDER_MISMATCH",
    "PROVIDER_CALL_FAILED",
    "NATIVE_INTERCEPT_CONTROL_FLOW_FALLTHROUGH",
    "NATIVE_SEARCH_NOT_INTERCEPTED",
    "ASTRBOT_TOOLS_ATTACHED_TO_NATIVE_SEARCH",
    "GROUNDING_MISSING",
    "UNEXPECTED_ANYSEARCH_FALLBACK",
    "FALLBACK_MULTIPLE_CALLS",
    "BROWSER_SEARCH_UNEXPECTED",
    "UNBOUND_OUTBOUND",
    "DUPLICATE_RESPONSE",
    "EXACT_TEXT_VIOLATION",
    "QUOTE_REPLY_VIOLATION",
    "AUXILIARY_MEDIA_VIOLATION",
    "UNEXPECTED_TOOL_CALL",
    "UNEXPECTED_MEMORY_WRITE",
    "REPLY_TIMEOUT",
    "REPLY_SENDER_MISMATCH",
]


def diagnose(assertions: list[AssertionResult]) -> DiagnosisResult:
    """Return the earliest declared failure boundary deterministically.

    Args:
        assertions: Requirement results in execution order.

    Returns:
        First boundary plus unique later failures.
    """
    failures = [
        item.failure_boundary
        for item in assertions
        if item.status == Status.FAIL and item.failure_boundary
    ]
    unique = list(dict.fromkeys(failures))
    if not unique:
        return DiagnosisResult(None, [])
    first = min(
        unique,
        key=lambda boundary: (
            _ORDER.index(boundary) if boundary in _ORDER else len(_ORDER)
        ),
    )
    return DiagnosisResult(
        first, [boundary for boundary in unique if boundary != first]
    )
