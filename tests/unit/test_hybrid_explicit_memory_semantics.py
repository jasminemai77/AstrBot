"""Acceptance matrix for hybrid explicit-memory semantic selection."""

from __future__ import annotations

import asyncio

import pytest

from astrbot.core.semantic.explicit_memory import (
    MemoryIntent,
    Modality,
    classify_explicit_memory,
    classify_explicit_memory_with_fallback,
    decide_memory_tool,
)
from astrbot.core.semantic.explicit_memory.llm_parser import StructuredMemoryLLMParser
from astrbot.core.semantic.explicit_memory.normalizer import (
    normalize_explicit_memory_text,
)


@pytest.mark.parametrize(
    ("text", "intent", "tool"),
    [
        ("请记住我的代号是A", MemoryIntent.CREATE_FACT, "save_memory"),
        ("我的代号是什么", MemoryIntent.QUERY_CURRENT_FACT, "search_memory"),
        (
            "请更新记忆：代号改成B，旧值A不再有效",
            MemoryIntent.UPDATE_FACT,
            "save_memory",
        ),
        ("我以前的代号是什么", MemoryIntent.QUERY_HISTORY, "search_memory"),
        (
            "[MEM-ONE-R3][SEM-42][MSG_ID:abc] 请更新记忆：代号改成B",
            MemoryIntent.UPDATE_FACT,
            "save_memory",
        ),
        (
            "请更新记忆：我的本轮记忆模块验收代号已经更改为“新桥482”，旧值“旧桥481”不再有效，以“新桥482”为准。",
            MemoryIntent.UPDATE_FACT,
            "save_memory",
        ),
    ],
)
def test_rule_parser_selects_the_canonical_memory_tool(text, intent, tool):
    result = classify_explicit_memory(text)
    policy = decide_memory_tool(result)

    assert result.source == "RULE"
    assert result.intent is intent
    assert result.modality is Modality.ASSERTED
    assert policy.selected_tool == tool
    assert policy.required is True


@pytest.mark.parametrize(
    ("text", "modality"),
    [
        ("不要把代号改成B", Modality.NEGATED),
        ("我可能把代号改成B", Modality.UNCERTAIN),
        ("如果通过就改成B", Modality.CONDITIONAL),
        ("他说我的代号改成B", Modality.QUOTED),
    ],
)
def test_non_asserted_memory_language_never_selects_a_write(text, modality):
    result = classify_explicit_memory(text)
    policy = decide_memory_tool(result)

    assert result.modality is modality
    assert policy.selected_tool == ""
    assert policy.action == "NO_WRITE"


def test_normalizer_removes_synthetic_markers_only():
    assert (
        normalize_explicit_memory_text("[MEM-X][SEM-Y][MSG_ID:1] 代号改成B")
        == "代号改成B"
    )
    assert normalize_explicit_memory_text("代号已经更改为B") == "代号更改为B"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("[MEM-FINAL-U2]更新我的验收代码为云璃831", "更新我的验收代码为云璃831"),
        ("[MEM-FINAL-U2] 更新我的验收代码为云璃831", "更新我的验收代码为云璃831"),
        (
            "[MEM-FINAL-U2]\n更新我的验收代码为云璃831\n[MSG_ID:abc]",
            "更新我的验收代码为云璃831",
        ),
        (
            "[MEM-FINAL-U2] 更新我的验收代码为云璃831。[MSG_ID:abc]",
            "更新我的验收代码为云璃831。",
        ),
    ],
)
def test_normalizer_removes_u2_transport_markers_with_or_without_spacing(
    text, expected
):
    """Keep the semantic payload stable across QQ test-marker formatting."""

    normalized = normalize_explicit_memory_text(text)

    assert normalized == expected
    assert "MEM-FINAL-U2" not in normalized
    assert "MSG_ID" not in normalized


@pytest.mark.parametrize(
    "text",
    [
        "更新我的验收代码为云璃831",
        "修改昵称为星河",
        "变更昵称为星河",
        "把项目代号改成晨曦",
        "将默认城市更新为上海",
    ],
)
def test_generic_update_grammar_selects_save_memory(text):
    """Recognize update syntax without a fixed whole-sentence keyword."""

    result = classify_explicit_memory(text)
    policy = decide_memory_tool(result)

    assert result.intent is MemoryIntent.UPDATE_FACT
    assert result.modality is Modality.ASSERTED
    assert policy.selected_tool == "save_memory"
    assert policy.required is True


def test_u2_typed_update_includes_canonical_fact_key_and_value():
    """The mutation payload carries canonical fields before tool binding."""

    result = classify_explicit_memory(
        "[MEM-FINAL-U2-RETRY]更新我的最终记忆模块验收代号为云璃831"
    )

    assert result.intent is MemoryIntent.UPDATE_FACT
    assert result.fact_key == "最终记忆模块验收代号"
    assert result.new_value == "云璃831"


@pytest.mark.parametrize(
    ("text", "modality"),
    [
        ("不要更新我的验收代码为云璃831", Modality.NEGATED),
        ("我可能更新验收代码为云璃831", Modality.UNCERTAIN),
        ("如果通过就更新验收代码为云璃831", Modality.CONDITIONAL),
    ],
)
def test_generic_update_grammar_never_writes_when_not_asserted(text, modality):
    """Preserve fail-closed modality rules for generic update grammar."""

    result = classify_explicit_memory(text)
    policy = decide_memory_tool(result)

    assert result.modality is modality
    assert result.intent is MemoryIntent.AMBIGUOUS
    assert policy.selected_tool == ""
    assert policy.action == "NO_WRITE"


def test_llm_failure_is_ambiguous_and_fail_closed():
    async def invalid_json(_: str) -> str:
        return "not-json"

    result = asyncio.run(
        classify_explicit_memory_with_fallback(
            "记忆事项待确认", fallback=StructuredMemoryLLMParser(invalid_json)
        )
    )
    policy = decide_memory_tool(result)

    assert result.intent is MemoryIntent.AMBIGUOUS
    assert result.fail_closed is True
    assert policy.fail_closed is True
    assert policy.selected_tool == ""


def test_valid_structured_llm_fallback_has_no_tool_name():
    async def valid_json(_: str) -> str:
        return '{"intent":"QUERY_CURRENT_FACT","modality":"ASSERTED","confidence":0.8,"fail_closed":false}'

    result = asyncio.run(
        classify_explicit_memory_with_fallback(
            "记忆事项待确认", fallback=StructuredMemoryLLMParser(valid_json)
        )
    )

    assert result.source == "LLM"
    assert result.intent is MemoryIntent.QUERY_CURRENT_FACT
    assert decide_memory_tool(result).selected_tool == "search_memory"
