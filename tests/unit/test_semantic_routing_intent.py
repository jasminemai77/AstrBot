"""Unit contracts for deterministic pre-route semantic evidence."""

from astrbot.core.semantic.routing_intent import (
    SemanticDomain,
    ToolPolicy,
    analyze_routing_intent,
)


def test_no_tools_is_a_global_tool_policy_not_a_capability_request() -> None:
    """Explicit tool negation cannot be mistaken for its object noun."""

    frame = analyze_routing_intent("只回答 STANDARD_MODEL_OK，不要调用任何工具。")

    assert frame.tool_policy is ToolPolicy.FORBID
    assert frame.primary_domain is SemanticDomain.GENERAL
    assert frame.execution_permitted is False


def test_negated_tool_object_is_not_positive_capability_evidence() -> None:
    """Tool nouns inside a negated scope do not become capability evidence."""

    frame = analyze_routing_intent("Please do not use any tools; reply in plain text.")

    assert frame.tool_policy is ToolPolicy.FORBID
    assert frame.primary_domain is SemanticDomain.GENERAL
    assert "CAPABILITY_OBJECT" not in frame.positive_evidence
    assert "TOOLS_FORBIDDEN" in frame.negative_evidence


def test_no_web_search_vetoes_native_search() -> None:
    """A negated web-search phrase never provides external-search evidence."""

    frame = analyze_routing_intent("不要搜索网络，告诉我 Gemini 的情况")

    assert frame.web_search_forbidden
    assert "WEB_SEARCH_FORBIDDEN" in frame.native_search_veto_reasons
    assert not frame.native_search_eligible


def test_office_plugin_search_is_a_capability_object() -> None:
    """Plugin capabilities outweigh the lexical search verb."""

    frame = analyze_routing_intent("搜索 Office 插件能力")

    assert frame.primary_domain is SemanticDomain.CAPABILITY
    assert frame.capability_operation == "SEARCH"
    assert frame.capability_query == "Office"
    assert not frame.external_target_evidence


def test_named_capability_availability_explanation_needs_no_generic_noun() -> None:
    """A named capability ID is enough for a catalog explanation request."""

    frame = analyze_routing_intent("explain create_office_file availability")

    assert frame.primary_domain is SemanticDomain.CAPABILITY
    assert frame.capability_operation == "EXPLAIN"
    assert frame.capability_id == "create_office_file"
    assert not frame.external_target_evidence


def test_recent_official_gemini_update_is_external_evidence() -> None:
    """Product updates require target plus freshness/source evidence."""

    frame = analyze_routing_intent("搜索 Gemini 最近官方更新")

    assert frame.primary_domain is SemanticDomain.EXTERNAL
    assert frame.external_target_evidence
    assert frame.external_freshness_or_source_evidence
    assert frame.native_search_eligible


def test_mixed_capability_and_external_clauses_fail_closed() -> None:
    """Sequenced internal and external work cannot partially execute."""

    frame = analyze_routing_intent("先列出插件能力，再搜索网上插件的最新消息")

    assert len(frame.clauses) == 2
    assert frame.mixed_intent
    assert not frame.execution_permitted


def test_clause_parser_keeps_internal_and_external_evidence_separate() -> None:
    """A sequencing separator produces independent clauses before routing."""

    frame = analyze_routing_intent(
        "First list plugin capabilities, then search the web for recent plugin news."
    )

    assert [clause.domain for clause in frame.clauses] == [
        SemanticDomain.CAPABILITY,
        SemanticDomain.EXTERNAL,
    ]
    assert frame.mixed_intent
    assert not frame.execution_permitted


def test_internal_scopes_are_veto_only_evidence() -> None:
    """Unimplemented internal scopes remain non-executable semantic evidence."""

    cases = {
        "搜索本地文件": "LOCAL_QUERY_EXECUTOR_NOT_IMPLEMENTED",
        "搜索聊天记录": "CONVERSATION_QUERY_EXECUTOR_NOT_IMPLEMENTED",
        "搜索我的记忆": "MEMORY_SCOPE",
    }
    for text, expected_veto in cases.items():
        frame = analyze_routing_intent(text)
        assert expected_veto in frame.native_search_veto_reasons
        assert not frame.native_search_eligible


def test_frame_is_immutable_and_contains_evidence_not_a_route() -> None:
    """Semantic parsing precedes, and cannot mutate, route or tier selection."""

    frame = analyze_routing_intent("  搜索   Gemini 最近 官方 更新  ")

    assert frame.original_text == "搜索 Gemini 最近 官方 更新"
    assert not hasattr(frame, "route_kind")
    assert not hasattr(frame, "selected_tier")
    try:
        frame.primary_domain = SemanticDomain.GENERAL
    except (AttributeError, TypeError):
        pass
    else:  # pragma: no cover - explicit contract failure path
        raise AssertionError("Semantic intent frames must be immutable")
