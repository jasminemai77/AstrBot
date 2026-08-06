from astrbot.core.agent.execution_policy import ExecutionLane


def test_fast_lane_no_tool():
    lane = ExecutionLane.from_route("fast", tool_required=False)
    assert lane == ExecutionLane.FAST
    assert lane.default_timeout == 15.0
    assert lane.default_max_steps == 1
    assert lane.holds_session_lock is True


def test_fast_route_with_tool_is_light():
    lane = ExecutionLane.from_route("fast", tool_required=True)
    assert lane == ExecutionLane.LIGHT_TOOL


def test_standard_with_tool_is_light():
    lane = ExecutionLane.from_route("standard", tool_required=True)
    assert lane == ExecutionLane.LIGHT_TOOL


def test_standard_no_tool_is_fast():
    lane = ExecutionLane.from_route("standard", tool_required=False)
    assert lane == ExecutionLane.FAST


def test_deep_route_is_heavy():
    lane = ExecutionLane.from_route("deep")
    assert lane == ExecutionLane.HEAVY
    assert lane.default_timeout == 120.0
    assert lane.default_max_steps == 8


def test_background_no_session_lock():
    lane = ExecutionLane.BACKGROUND
    assert lane.holds_session_lock is False
    assert lane.default_timeout == 300.0


def test_heavy_holds_lock():
    assert ExecutionLane.HEAVY.holds_session_lock is True
