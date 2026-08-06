from astrbot.core.agent.tool import ToolOutcome


def test_tool_outcome_unavailable_detected():
    """AnySearch-style 'temporarily unavailable' should be result_invalid."""
    outcome = ToolOutcome(
        status="success",
        content="Search service is temporarily unavailable. Please try again later.",
    )
    outcome.classify_result()
    assert outcome.result_valid is False
    assert outcome.result_status == "unavailable"


def test_tool_outcome_empty_result():
    """Empty content on success should be detected."""
    outcome = ToolOutcome(status="success", content="")
    outcome.classify_result()
    assert outcome.result_valid is False
    assert outcome.result_status == "empty"


def test_tool_outcome_success_is_conservative_without_bound_evidence():
    """Execution success alone must not prove result validity."""
    outcome = ToolOutcome(
        status="success",
        content="Gold price today: $1950/oz. Source: LBMA.",
    )
    outcome.classify_result()
    assert outcome.result_valid is False
    assert outcome.result_status == "unknown"


def test_tool_outcome_failed_status():
    """Failed execution should always be invalid."""
    outcome = ToolOutcome(status="failed", error_code="tool_timeout")
    outcome.classify_result()
    assert outcome.result_valid is False
    assert outcome.result_status == "invalid"


def test_tool_outcome_direct_sent_delivery():
    """Direct sent with side effect should track delivery."""
    outcome = ToolOutcome(
        status="direct_sent",
        side_effect_performed=True,
        content="Sent: song delivered",
    )
    outcome.classify_result()
    assert outcome.delivery_status == "sent"
    assert outcome.result_valid is False
    assert outcome.result_status == "unknown"


def test_tool_outcome_direct_sent_no_side_effect():
    """Direct sent without side effect is invalid."""
    outcome = ToolOutcome(status="direct_sent", side_effect_performed=False)
    outcome.classify_result()
    assert outcome.delivery_status == "not_sent"
    assert outcome.result_valid is False
    assert outcome.result_status == "invalid"


def test_tool_outcome_not_configured_detected():
    """'API key is not configured' should be unavailable."""
    outcome = ToolOutcome(
        status="success",
        content="Error: Tavily API key is not configured.",
    )
    outcome.classify_result()
    assert outcome.result_valid is False
    assert outcome.result_status == "unavailable"
