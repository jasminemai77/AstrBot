import time
from astrbot.core.agent.context_assembler import (
    ContextAssembler,
    ContextItem,
    ContextPriority,
)


def test_submit_and_assemble():
    ca = ContextAssembler()
    ca.submit(ContextItem(
        content="User asked about weather", priority=ContextPriority.USER_REQUEST,
        confidence=1.0,
    ))
    ca.submit(ContextItem(
        content="Alice likes short replies", priority=ContextPriority.PERSON_PROFILE,
        confidence=0.7,
    ))
    result = ca.assemble()
    assert len(result) >= 1
    assert result[0].priority == ContextPriority.USER_REQUEST


def test_deduplicate_by_hash():
    ca = ContextAssembler()
    ca.submit(ContextItem(
        content="same content", priority=ContextPriority.WORKING_STATE,
        confidence=0.5, timestamp=100.0,
    ))
    ca.submit(ContextItem(
        content="same content", priority=ContextPriority.WORKING_STATE,
        confidence=0.9, timestamp=200.0,
    ))
    result = ca.assemble()
    # Same hash → deduplicated, keeps higher confidence
    matching = [r for r in result if r.content == "same content"]
    assert len(matching) == 1
    assert matching[0].confidence == 0.9


def test_priority_ordering():
    ca = ContextAssembler()
    ca.submit(ContextItem(content="memory", priority=ContextPriority.LONG_TERM_MEMORY))
    ca.submit(ContextItem(content="evidence", priority=ContextPriority.FRESH_EVIDENCE))
    ca.submit(ContextItem(content="request", priority=ContextPriority.USER_REQUEST))
    result = ca.assemble()
    assert result[0].content == "request"
    assert result[1].content == "evidence"
    assert result[2].content == "memory"


def test_diagnostics_excluded_by_default():
    ca = ContextAssembler()
    ca.submit(ContextItem(content="error", priority=ContextPriority.ERROR_DIAGNOSTICS))
    result = ca.assemble()
    assert len(result) == 0


def test_diagnostics_included_when_enabled():
    ca = ContextAssembler(include_diagnostics=True)
    ca.submit(ContextItem(content="error", priority=ContextPriority.ERROR_DIAGNOSTICS))
    result = ca.assemble()
    assert len(result) == 1
    assert result[0].content == "error"


def test_empty_content_skipped():
    ca = ContextAssembler()
    ca.submit(ContextItem(content="   ", priority=ContextPriority.USER_REQUEST))
    result = ca.assemble()
    assert len(result) == 0
