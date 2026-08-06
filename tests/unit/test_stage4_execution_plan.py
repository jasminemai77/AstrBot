from astrbot.core.agent.execution_plan import ExecutionPlan, PLAN_NOT_EXECUTED


def test_execution_plan_is_required_when_tool_selected():
    plan = ExecutionPlan(selected_tool="search_tool")
    assert plan.is_required() is True


def test_execution_plan_not_required_for_chat():
    plan = ExecutionPlan(intent="chat")
    assert plan.is_required() is False


def test_execution_plan_to_dict():
    plan = ExecutionPlan(
        run_id="run-1", intent="search", selected_tool="browser_search",
        required_evidence=["fresh_web"], risk_level="R2", timeout_seconds=45.0,
    )
    d = plan.to_dict()
    assert d["selected_tool"] == "browser_search"
    assert d["required_evidence"] == ["fresh_web"]
    assert d["timeout_seconds"] == 45.0
    assert d["risk_level"] == "R2"


def test_execution_plan_defaults():
    plan = ExecutionPlan()
    assert plan.allow_parameter_repair is True
    assert plan.allow_fallback is True
    assert plan.requires_confirmation is False
    assert plan.direct_execution_allowed is False
    assert plan.max_attempts == 1


def test_plan_not_executed_constant():
    assert PLAN_NOT_EXECUTED == "PLAN_NOT_EXECUTED"
