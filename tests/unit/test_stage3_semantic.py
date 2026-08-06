from astrbot.core.agent.execution_policy import AgentExecutionPolicy
from astrbot.core.agent.semantic_state import SemanticState, infer_semantic_state


def test_policy_preserve_tools_defaults_true():
    policy = AgentExecutionPolicy(route="standard")
    assert policy.preserve_tools is True


def test_policy_fast_route_preserve_tools_false_from_value():
    policy = AgentExecutionPolicy.from_value(
        {"route": "fast", "max_steps": 1, "tool_timeout_seconds": 30}
    )
    assert policy is not None
    assert policy.preserve_tools is False


def test_policy_explicit_preserve_tools():
    policy = AgentExecutionPolicy.from_value(
        {
            "route": "fast",
            "max_steps": 1,
            "tool_timeout_seconds": 30,
            "preserve_tools": True,
        }
    )
    assert policy is not None
    assert policy.preserve_tools is True


def test_semantic_state_new_fields():
    state = SemanticState()
    for attr in (
        "tool_required",
        "preferred_capability_types",
        "functional_categories",
        "risk_level",
        "direct_execution_allowed",
        "source",
    ):
        assert hasattr(state, attr), f"Missing field: {attr}"
    assert state.source == "deterministic"


def test_infer_search_sets_tool_required():
    state = infer_semantic_state("帮我搜索一下今天的新闻")
    assert state.tool_required is True
    assert "web_search" in state.preferred_capability_types


def test_infer_chat_no_tool():
    state = infer_semantic_state("嗯嗯")
    assert state.tool_required is False


def test_infer_vision_risk():
    state = infer_semantic_state("看看这张图片", has_image=True)
    assert state.should_use_vision is True
    assert state.risk_level == "R1"


def test_functional_categories_use_stable_internal_values():
    assert infer_semantic_state("帮我搜索一下今天的新闻").functional_categories == [
        "search"
    ]
    assert infer_semantic_state(
        "看看这张图片", has_image=True
    ).functional_categories == ["image_understanding"]
    assert infer_semantic_state(
        "听听这段语音", has_audio=True
    ).functional_categories == ["unknown"]
    assert infer_semantic_state("帮我总结这个视频").functional_categories == ["unknown"]
    assert infer_semantic_state("请记住我的偏好").functional_categories == ["unknown"]
    assert infer_semantic_state("这个是什么意思").functional_categories == ["chat"]
