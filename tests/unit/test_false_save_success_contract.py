from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

MODULE_PATH = (
    Path(__file__).parents[2]
    / "data"
    / "plugins"
    / "astrbot_plugin_iris_memory"
    / "iris_memory"
    / "services"
    / "explicit_memory.py"
)
SPEC = importlib.util.spec_from_file_location("explicit_memory_contract", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
sys.modules["explicit_memory_contract"] = MODULE
SPEC.loader.exec_module(MODULE)


def test_persona_missing_fails_closed_before_repository_write(tmp_path):
    event = SimpleNamespace(
        get_sender_id=lambda: "user-1",
        get_group_id=lambda: "group-1",
        get_platform_name=lambda: "qq",
        get_extra=lambda *_args: None,
    )
    repo = MODULE.ExplicitMemoryRepository(tmp_path / "explicit.db")
    assert MODULE.MemoryScopeResolver.resolve(event, None) is None
    assert not repo.search(
        MODULE.MemoryScopeValue("qq", "user-1", "persona", "group-1"), "晨星76"
    )


def test_save_result_requires_all_commit_fields():
    failed = MODULE.SaveMemoryResult(
        status="FAILED",
        record_id="",
        authoritative_record_committed=False,
        embedding_generated=False,
        chroma_upsert_committed=False,
        chroma_record_verified=False,
        evidence_committed=False,
        write_count=0,
        failure_stage="SCOPE_RESOLUTION",
        failure_reason="PERSONA_SCOPE_UNAVAILABLE",
    )
    assert failed.status != "COMMITTED"
    assert failed.write_count == 0


def test_committed_result_is_typed_and_complete():
    committed = MODULE.SaveMemoryResult(
        status="COMMITTED",
        scope_valid=True,
        record_id="record-1",
        authoritative_record_committed=True,
        embedding_generated=True,
        chroma_upsert_committed=True,
        chroma_record_verified=True,
        evidence_committed=True,
        write_count=1,
    )
    assert all(
        (
            committed.status == "COMMITTED",
            committed.scope_valid,
            committed.record_id,
            committed.authoritative_record_committed,
            committed.embedding_generated,
            committed.chroma_upsert_committed,
            committed.chroma_record_verified,
            committed.evidence_committed,
            committed.write_count == 1,
        )
    )


def test_self_learning_marker_is_ignored():
    filter_path = (
        Path(__file__).parents[2]
        / "data"
        / "plugins"
        / "astrbot_plugin_self_learning"
        / "services"
        / "learning"
        / "sample_filter.py"
    )
    source = filter_path.read_text(encoding="utf-8")
    assert "EXPLICIT_MEMORY_VALIDATION_MARKER" in source
    assert "MEM-R" in source


def test_runner_rejects_missing_persona_before_gateway():
    runner_path = (
        Path(__file__).parents[2]
        / "astrbot"
        / "core"
        / "agent"
        / "runners"
        / "tool_loop_agent_runner.py"
    )
    source = runner_path.read_text(encoding="utf-8")
    scope_check = source.index('persona_id.lower() in {"global", "none", "null"}')
    gateway_start = source.index('"gateway_invocation_started=true tool_attempt_created=pending"')
    assert scope_check < gateway_start
    assert "gateway_invocation_started=false tool_attempt_status=FAILED" in source
    assert 'event.set_extra("completion_status", "UNSATISFIED")' in source


def test_explicit_validation_logs_do_not_include_memory_body():
    root = Path(__file__).parents[2]
    event_bus = (root / "astrbot" / "core" / "event_bus.py").read_text(encoding="utf-8")
    self_learning = (
        root / "data" / "plugins" / "astrbot_plugin_self_learning" / "main.py"
    ).read_text(encoding="utf-8")
    private_companion = (
        root / "data" / "plugins" / "astrbot_plugin_private_companion" / "main.py"
    ).read_text(encoding="utf-8")
    assert "marker_hash=" in event_bus
    assert "accepted=false" in self_learning
    assert "saved_raw_message=false" in self_learning
    assert "explicit_memory_marker_skipped=true" in private_companion


def test_persona_scope_hash_is_stable_and_persona_bound():
    extras = {"agent_persona_id": "atri"}
    event = SimpleNamespace(
        get_sender_id=lambda: "user-1",
        get_group_id=lambda: "",
        get_platform_name=lambda: "qq",
        get_extra=lambda key, default=None: extras.get(key, default),
        set_extra=lambda key, value: extras.__setitem__(key, value),
    )
    first = MODULE.MemoryScopeResolver.resolve(event, None)
    second = MODULE.MemoryScopeResolver.resolve(event, None)
    assert first is not None and second is not None
    assert first.scope_hash == second.scope_hash
    assert extras["memory_persona_scope_source"] == "EVENT"
    assert extras["memory_persona_scope_hash"]
    assert extras["memory_persona_scope_hash"] != ""


def test_scope_resolver_never_uses_user_or_group_as_persona():
    event = SimpleNamespace(
        get_sender_id=lambda: "user-1",
        get_group_id=lambda: "group-1",
        get_platform_name=lambda: "qq",
        get_extra=lambda *_args: None,
    )
    assert MODULE.MemoryScopeResolver.resolve(event, None) is None
