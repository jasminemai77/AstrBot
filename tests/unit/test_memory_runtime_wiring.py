"""Focused contracts for Iris runtime memory tool wiring."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from data.plugins.astrbot_plugin_semantic_router.control_plane import (
    AgentControlPlane,
    Principal,
)

ROOT = Path(__file__).resolve().parents[2]
IRIS = ROOT / "data/plugins/astrbot_plugin_iris_memory"


def test_explicit_save_uses_commit_transaction_and_embedding_readiness() -> None:
    """Keep explicit memory writes on the commit-aware service path."""

    source = (IRIS / "main.py").read_text(encoding="utf-8")
    assert "self._service.capture_and_store_memory(" in source
    assert "explicit_tool_validation=self.explicit_memory_tool_validation" in source
    assert "self._service.is_embedding_ready()" in source
    assert "self._service.capture.capture_memory(" not in source


def test_memory_snapshot_rechecks_delayed_embedding_readiness() -> None:
    """Do not preserve a transient startup readiness result forever."""

    source = (IRIS / "main.py").read_text(encoding="utf-8")
    snapshot_start = source.index("def get_runtime_memory_authorization_snapshot")
    snapshot_end = source.index("    @filter", snapshot_start)
    snapshot_source = source[snapshot_start:snapshot_end]
    assert "self.runtime_memory_tools_ready = bool(" in snapshot_source
    assert "self._service.is_embedding_ready()" in snapshot_source
    readiness_check = snapshot_source.index("self.runtime_memory_tools_ready = bool(")
    readiness_gate = snapshot_source.index("if not self.runtime_memory_tools_ready:")
    assert readiness_check < readiness_gate
    assert (
        "self.get_runtime_memory_authorization_snapshot()"
        in source[source.index("async def initialize") : snapshot_start]
    )


def test_capture_ok_is_emitted_only_after_storage_commit() -> None:
    """Prevent success evidence before durable storage succeeds."""

    engine = (IRIS / "iris_memory/capture/capture_engine.py").read_text(
        encoding="utf-8"
    )
    business = (IRIS / "iris_memory/services/business_service.py").read_text(
        encoding="utf-8"
    )
    assert "capture_log.capture_ok(" not in engine
    assert business.index("await self._store_memory_by_layer(memory)") < business.index(
        "capture_log.capture_ok("
    )
    assert 'capture_log.capture_failed(user_id, "STORAGE_COMMIT_FAILED")' in business


def test_explicit_validation_disables_automatic_memory_capture() -> None:
    """Keep explicit memory validation isolated from background writes."""

    source = (IRIS / "iris_memory/processing/message_processor.py").read_text(
        encoding="utf-8"
    )
    assert source.count("iris_memory_automatic_capture_skipped") >= 2
    assert "explicit_memory_tool_validation" in source


def test_explicit_validation_disables_background_memory_mutations() -> None:
    """Disable Iris background writers before their schedulers are started."""

    initializer = (IRIS / "iris_memory/services/initializer.py").read_text(
        encoding="utf-8"
    )
    service = (IRIS / "iris_memory/services/memory_service.py").read_text(
        encoding="utf-8"
    )
    main = (IRIS / "main.py").read_text(encoding="utf-8")
    assert "self._deps.explicit_memory_tool_validation = bool(" in service
    assert "if self._deps.explicit_memory_tool_validation:" in initializer
    assert 'self._logger.info("reinforcement_mutation_disabled=true")' in initializer
    assert "False\n                if getattr(" in initializer
    assert "scheduled_memory_write_disabled=true" in main
    assert "mutation_enabled=false" in main


def test_memory_router_strips_markers_and_selects_canonical_tools() -> None:
    """Keep explicit memory intents ahead of generic search selection."""

    source = (
        ROOT / "data/plugins/astrbot_plugin_semantic_router/control_plane.py"
    ).read_text(encoding="utf-8")
    assert "classify_explicit_memory" in source
    assert "decide_memory_tool" in source
    assert "preferred_tools = [memory_policy.selected_tool]" in source
    assert 'event.set_extra("explicit_memory_intent"' in source
    assert 'event.set_extra("required_memory_tool_name"' in source
    assert 'plan.selected_tool in {"save_memory", "search_memory"}' in source


def test_original_r3_update_routes_to_save_before_authorization_snapshot() -> None:
    """The rule parser must outrank generic current-fact query heuristics."""

    active = [
        {"name": "save_memory", "status": "active", "risk": "R2"},
        {"name": "search_memory", "status": "active", "risk": "R1"},
    ]
    extras = {}
    plane = AgentControlPlane.__new__(AgentControlPlane)
    plane.enforce = True
    plane.fast_provider = "fast"
    plane.standard_provider = "standard"
    plane._provider_breakers = {}
    plane._tool_breakers = {}
    plane.store = SimpleNamespace(
        get_mode=lambda principal_id, umo: None,
        capabilities=lambda active_only=False: active,
        capability=lambda name: next(
            (item for item in active if item["name"] == name), None
        ),
    )
    plane.resolve_principal = lambda event: Principal(
        principal_id="qq:10001",
        platform_id="qq",
        sender_id="10001",
        role="member",
    )
    event = SimpleNamespace(
        unified_msg_origin="qq:private:10001",
        message_obj=SimpleNamespace(message=[]),
        get_extra=lambda key, default=None: extras.get(key, default),
        set_extra=lambda key, value: extras.__setitem__(key, value),
    )
    r3 = (
        "[MEM-ONE-R3]请更新记忆：我的本轮记忆模块验收代号已经更改为“新桥482”，"
        "旧值“旧桥481”不再有效，以“新桥482”为准。"
    )

    plan = plane.build_route_plan(event, r3)

    assert plan is not None
    assert plan.selected_tool == "save_memory"
    assert plan.tool_required is True
    assert extras["explicit_memory_semantic_source"] == "RULE"
    assert extras["explicit_memory_intent"] == "UPDATE_FACT"
    assert extras["explicit_memory_modality"] == "ASSERTED"


@pytest.mark.parametrize(
    "u2",
    [
        "[MEM-FINAL-U2]更新我的验收代码为云璃831",
        "[MEM-FINAL-U2] 更新我的验收代码为云璃831",
        "更新我的验收代码为云璃831",
    ],
)
def test_u2_generic_update_routes_to_save_before_authorization_snapshot(
    u2: str,
) -> None:
    """Route the real U2 grammar through deterministic memory selection."""

    active = [
        {"name": "save_memory", "status": "active", "risk": "R2"},
        {"name": "search_memory", "status": "active", "risk": "R1"},
    ]
    extras = {}
    plane = AgentControlPlane.__new__(AgentControlPlane)
    plane.enforce = True
    plane.fast_provider = "fast"
    plane.standard_provider = "standard"
    plane._provider_breakers = {}
    plane._tool_breakers = {}
    plane.store = SimpleNamespace(
        get_mode=lambda principal_id, umo: None,
        capabilities=lambda active_only=False: active,
        capability=lambda name: next(
            (item for item in active if item["name"] == name), None
        ),
    )
    plane.resolve_principal = lambda event: Principal(
        principal_id="qq:10001",
        platform_id="qq",
        sender_id="10001",
        role="member",
    )
    event = SimpleNamespace(
        unified_msg_origin="qq:private:10001",
        message_obj=SimpleNamespace(message=[]),
        get_extra=lambda key, default=None: extras.get(key, default),
        set_extra=lambda key, value: extras.__setitem__(key, value),
    )

    plan = plane.build_route_plan(event, u2)

    assert plan is not None
    assert plan.route == "standard"
    assert plan.selected_tool == "save_memory"
    assert plan.tool_required is True
    assert extras["mutation_signal_present"] is True
    assert extras["explicit_memory_intent"] == "UPDATE_FACT"
    assert extras["mutation_success_reply_allowed"] is False


@pytest.mark.parametrize(
    "text",
    [
        "不要更新我的验收代码为云璃831",
        "我可能更新验收代码为云璃831",
        "如果通过就更新验收代码为云璃831",
    ],
)
def test_nonasserted_update_never_falls_back_to_fast_chat(text: str) -> None:
    """Keep mutation-language failures out of unconstrained chat replies."""

    active = [{"name": "save_memory", "status": "active", "risk": "R2"}]
    extras = {}
    plane = AgentControlPlane.__new__(AgentControlPlane)
    plane.enforce = True
    plane.fast_provider = "fast"
    plane.standard_provider = "standard"
    plane._provider_breakers = {}
    plane._tool_breakers = {}
    plane.store = SimpleNamespace(
        get_mode=lambda principal_id, umo: None,
        capabilities=lambda active_only=False: active,
        capability=lambda name: next(
            (item for item in active if item["name"] == name), None
        ),
    )
    plane.resolve_principal = lambda event: Principal(
        principal_id="qq:10001",
        platform_id="qq",
        sender_id="10001",
        role="member",
    )
    event = SimpleNamespace(
        unified_msg_origin="qq:private:10001",
        message_obj=SimpleNamespace(message=[]),
        get_extra=lambda key, default=None: extras.get(key, default),
        set_extra=lambda key, value: extras.__setitem__(key, value),
    )

    plan = plane.build_route_plan(event, text)

    assert plan is not None
    assert plan.route == "standard"
    assert plan.selected_tool == ""
    assert plan.tool_required is False
    assert extras["mutation_signal_present"] is True
    assert extras["mutation_success_reply_allowed"] is False


def test_mutation_guard_is_bound_to_authoritative_save_result() -> None:
    """Permit a success reply only after the Runner verifies a committed result."""

    runner_source = (
        ROOT / "astrbot/core/agent/runners/tool_loop_agent_runner.py"
    ).read_text(encoding="utf-8")
    router_source = (
        ROOT / "data/plugins/astrbot_plugin_semantic_router/main.py"
    ).read_text(encoding="utf-8")

    assert (
        'event.set_extra("mutation_success_reply_allowed", committed)' in runner_source
    )
    assert 'event.set_extra("mutation_success_reply_allowed", False)' in router_source
    assert 'event.set_extra("memory_mutation_reply_guard", "BLOCKED")' in router_source


@pytest.mark.parametrize(
    ("tool_name", "arguments"),
    [
        ("save_memory", {"content": "test fact"}),
        ("search_memory", {"query": "test fact"}),
    ],
)
def test_explicit_memory_snapshot_authorizes_stably(tool_name, arguments) -> None:
    """The startup snapshot authorizes both canonical Iris tools every time."""

    plane = AgentControlPlane.__new__(AgentControlPlane)
    plane.resolve_principal = lambda event: SimpleNamespace(
        principal_id="aiocqhttp:member",
        role="member",
        restricted=False,
    )
    plane.store = SimpleNamespace(
        capability=lambda name: {"status": "active", "risk": "R2"},
        register_violation=lambda principal_id: None,
    )
    extras = {
        "agent_execution_policy": {"allowed_tools": [tool_name]},
        "memory_authorization_snapshot_generation": 1,
        "deterministic_memory_tool": {
            "name": tool_name,
            "arguments": arguments,
        },
    }
    event = SimpleNamespace(
        get_extra=lambda key, default=None: extras.get(key, default),
        set_extra=lambda key, value: extras.__setitem__(key, value),
    )

    for _ in range(10):
        allowed, _, _ = plane.authorize_tool(event, tool_name, arguments)
        assert allowed is True
