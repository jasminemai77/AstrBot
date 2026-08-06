"""Requirement assertions for the text and native-search QQ canaries."""

from __future__ import annotations

from .models import AssertionResult, AstrBotEvidence, OneBotReplyEvent, Status


def _result(
    name: str,
    expected: str,
    actual: object,
    ok: bool | None,
    boundary: str | None,
) -> AssertionResult:
    """Create a compact assertion result.

    Args:
        name: Requirement label.
        expected: Required value description.
        actual: Redacted observed value.
        ok: Whether requirement passed.
        boundary: Failure boundary when requirement fails.

    Returns:
        Immutable assertion record.
    """
    return AssertionResult(
        name,
        Status.NOT_RUN if ok is None else Status.PASS if ok else Status.FAIL,
        expected,
        str(actual),
        [],
        None if ok else boundary,
    )


def _provider_matches(value: str | None, expected_provider: str) -> bool:
    """Match an expected provider against an optional provider/model identifier.

    Args:
        value: Provider ID recorded by the runtime.
        expected_provider: Provider source ID expected by the canary.

    Returns:
        Whether the source component of the identifier matches.
    """
    return str(value or "").split("/", 1)[0] == expected_provider


def assert_text(
    evidence: AstrBotEvidence, reply: OneBotReplyEvent | None
) -> list[AssertionResult]:
    """Assert the APINebula exact-text route.

    Args:
        evidence: Incremental AstrBot evidence.
        reply: Correlated bot reply, if received.

    Returns:
        Ordered text-canary requirement results.
    """
    outbound = evidence.outbound
    return [
        _result(
            "text_onebot_inbound",
            "true",
            evidence.onebot_inbound,
            evidence.onebot_inbound,
            "INBOUND_TIMEOUT",
        ),
        _result(
            "text_canary_target_match",
            "true",
            evidence.canary_target_match,
            evidence.canary_target_match is True,
            "IDENTITY_MISMATCH",
        ),
        _result(
            "text_route",
            "TEXT",
            evidence.route_kind,
            evidence.route_kind == "TEXT",
            "ROUTER_MISMATCH",
        ),
        _result(
            "text_primary_provider",
            "apinebula_gemini",
            evidence.provider.selected_provider,
            _provider_matches(evidence.provider.selected_provider, "apinebula_gemini")
            and evidence.provider.call_role == "PRIMARY_REPLY",
            "PRIMARY_PROVIDER_MISMATCH",
        ),
        _result(
            "text_provider_success",
            "OPENAI_COMPAT succeeded",
            f"{evidence.provider.provider_protocol}/{evidence.provider.call_succeeded}",
            evidence.provider.provider_protocol == "OPENAI_COMPAT"
            and evidence.provider.call_succeeded,
            "PROVIDER_CALL_FAILED",
        ),
        _result(
            "text_exact_reply",
            "APINEBULA_QQ_TEXT_OK",
            reply.text_hash if reply else "missing",
            reply is not None and reply.text == "APINEBULA_QQ_TEXT_OK",
            "EXACT_TEXT_VIOLATION",
        ),
        _result(
            "text_quote_reply",
            "false",
            reply.quote_reply if reply else "missing",
            reply is not None and not reply.quote_reply,
            "QUOTE_REPLY_VIOLATION",
        ),
        _result(
            "text_auxiliary_media",
            "image_count=0",
            reply.image_count if reply else "missing",
            reply is not None and reply.image_count == 0,
            "AUXILIARY_MEDIA_VIOLATION",
        ),
        _result(
            "text_tool_calls",
            "0",
            outbound.tool_call_count,
            None if outbound.tool_call_count is None else outbound.tool_call_count == 0,
            "UNEXPECTED_TOOL_CALL",
        ),
        _result(
            "text_memory_writes",
            "0",
            outbound.memory_write_count,
            None
            if outbound.memory_write_count is None
            else outbound.memory_write_count == 0,
            "UNEXPECTED_MEMORY_WRITE",
        ),
    ]


def assert_native_search(
    evidence: AstrBotEvidence, reply: OneBotReplyEvent | None
) -> list[AssertionResult]:
    """Assert Gemini native-search behavior and protected outbound delivery.

    Args:
        evidence: Incremental AstrBot evidence.
        reply: Correlated non-empty bot reply, if received.

    Returns:
        Ordered native-search requirement results.
    """
    native = evidence.native_search
    outbound = evidence.outbound
    fallback_ok = (
        native.anysearch_fallback_used is True
        and native.anysearch_fallback_call_count == 1
    )
    return [
        _result(
            "search_onebot_inbound",
            "true",
            evidence.onebot_inbound,
            evidence.onebot_inbound,
            "INBOUND_TIMEOUT",
        ),
        _result(
            "search_canary_target_match",
            "true",
            evidence.canary_target_match,
            evidence.canary_target_match is True,
            "IDENTITY_MISMATCH",
        ),
        _result(
            "native_search_claim",
            "decision, handler, and event claim true",
            (native.decision_created, native.handler_entered, native.event_claimed),
            all(
                value is True
                for value in (
                    native.decision_created,
                    native.handler_entered,
                    native.event_claimed,
                )
            ),
            "NATIVE_INTERCEPT_CONTROL_FLOW_FALLTHROUGH",
        ),
        _result(
            "native_search_dispatch",
            "started and completed true; standard dispatch false",
            (
                native.dispatch_started,
                native.dispatch_completed,
                native.standard_pipeline_suppressed,
                native.standard_llm_dispatch,
            ),
            all(
                value is True
                for value in (
                    native.dispatch_started,
                    native.dispatch_completed,
                    native.standard_pipeline_suppressed,
                )
            )
            and native.standard_llm_dispatch is False,
            "NATIVE_INTERCEPT_CONTROL_FLOW_FALLTHROUGH",
        ),
        _result(
            "native_search_route",
            "claimed native dispatch, provider match, and consumed event",
            (evidence.route_kind, native.event_consumed),
            evidence.route_kind == "NATIVE_SEARCH"
            and native.event_claimed is True
            and native.dispatch_started is True
            and native.dispatch_completed is True
            and native.standard_llm_dispatch is False
            and native.event_consumed is True,
            "NATIVE_INTERCEPT_CONTROL_FLOW_FALLTHROUGH",
        ),
        _result(
            "native_search_provider",
            "primary apinebula_gemini_native_search",
            evidence.provider.selected_provider,
            None
            if evidence.route_kind != "NATIVE_SEARCH"
            else _provider_matches(
                evidence.provider.selected_provider, "apinebula_gemini_native_search"
            )
            and evidence.provider.call_role == "PRIMARY_REPLY"
            and evidence.provider.provider_protocol == "GEMINI_NATIVE"
            and evidence.provider.call_succeeded,
            "PRIMARY_PROVIDER_MISMATCH",
        ),
        _result(
            "native_search_tools_absent",
            "false",
            native.tools_attached,
            None
            if evidence.route_kind != "NATIVE_SEARCH" or native.tools_attached is None
            else native.tools_attached is False,
            "ASTRBOT_TOOLS_ATTACHED_TO_NATIVE_SEARCH",
        ),
        _result(
            "native_search_grounding",
            "all grounding fields true or one fallback",
            (
                native.grounding_metadata_present,
                native.grounding_chunks_present,
                native.grounding_citations_present,
            ),
            None
            if evidence.route_kind != "NATIVE_SEARCH"
            or (
                native.grounding_metadata_present is None
                and native.grounding_chunks_present is None
                and native.grounding_citations_present is None
            )
            else all(
                (
                    native.grounding_metadata_present,
                    native.grounding_chunks_present,
                    native.grounding_citations_present,
                )
            )
            or fallback_ok,
            "GROUNDING_MISSING",
        ),
        _result(
            "native_search_fallback",
            "false or exactly one",
            native.anysearch_fallback_call_count,
            None
            if evidence.route_kind != "NATIVE_SEARCH"
            else native.anysearch_fallback_used is not True
            or native.anysearch_fallback_call_count == 1,
            "FALLBACK_MULTIPLE_CALLS",
        ),
        _result(
            "browser_search",
            "false",
            native.browser_search_called,
            None
            if evidence.route_kind != "NATIVE_SEARCH"
            or native.browser_search_called is None
            else native.browser_search_called is False,
            "BROWSER_SEARCH_UNEXPECTED",
        ),
        _result(
            "unbound_outbound",
            "0",
            outbound.unbound_outbound_count,
            outbound.unbound_outbound_count == 0,
            "UNBOUND_OUTBOUND",
        ),
        _result(
            "duplicate_response",
            "0",
            outbound.duplicate_final_response,
            outbound.duplicate_final_response == 0,
            "DUPLICATE_RESPONSE",
        ),
        _result(
            "search_reply_received",
            "non-empty",
            reply.text_hash if reply else "missing",
            reply is not None and bool(reply.text.strip()),
            "REPLY_TIMEOUT",
        ),
    ]
