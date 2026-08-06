"""Tests for text and native-search canary requirements."""

from datetime import UTC, datetime

from scripts.qq_canary.assertions import assert_native_search, assert_text
from scripts.qq_canary.models import AstrBotEvidence, OneBotReplyEvent


def test_text_assertion_surfaces_earliest_identity_failure() -> None:
    """A failed identity match is represented as a focused boundary."""
    evidence = AstrBotEvidence(onebot_inbound=True, canary_target_match=False)
    reply = OneBotReplyEvent(
        "qq:***0001#hash",
        datetime.now(UTC).isoformat(),
        "APINEBULA_QQ_TEXT_OK",
        "hash",
        0,
        False,
    )
    results = assert_text(evidence, reply)
    identity = next(item for item in results if item.name == "text_canary_target_match")
    assert identity.failure_boundary == "IDENTITY_MISMATCH"


def test_text_provider_accepts_provider_model_identifier() -> None:
    """A slash-qualified provider ID still identifies the expected source."""
    evidence = AstrBotEvidence(onebot_inbound=True, canary_target_match=True)
    evidence.provider.selected_provider = "apinebula_gemini/gemini-3.5-flash"
    evidence.provider.call_role = "PRIMARY_REPLY"
    results = assert_text(evidence, None)
    provider = next(item for item in results if item.name == "text_primary_provider")
    assert provider.status.value == "PASS"


def test_unknown_text_counts_are_not_failures() -> None:
    """Absent positive tool and memory evidence remains undetermined."""
    results = assert_text(AstrBotEvidence(), None)
    counts = {item.name: item for item in results}
    assert counts["text_tool_calls"].status.value == "NOT_RUN"
    assert counts["text_memory_writes"].status.value == "NOT_RUN"


def test_native_downstream_assertions_are_not_run_before_intercept() -> None:
    """Missing native interception cannot imply downstream native failures."""
    results = assert_native_search(AstrBotEvidence(), None)
    values = {item.name: item for item in results}
    assert values["native_search_provider"].status.value == "NOT_RUN"
    assert values["native_search_tools_absent"].status.value == "NOT_RUN"
    assert values["native_search_grounding"].status.value == "NOT_RUN"
    assert values["browser_search"].status.value == "NOT_RUN"


def test_native_route_requires_claim_dispatch_and_consumption() -> None:
    """A route label alone must not be reported as a native interception."""

    evidence = AstrBotEvidence(onebot_inbound=True, canary_target_match=True)
    evidence.route_kind = "NATIVE_SEARCH"
    evidence.native_search.route_kind = "NATIVE_SEARCH"
    results = assert_native_search(evidence, None)
    route = next(item for item in results if item.name == "native_search_route")
    assert route.status.value == "FAIL"
    assert route.failure_boundary == "NATIVE_INTERCEPT_CONTROL_FLOW_FALLTHROUGH"
