"""Tests for redacted base-runtime asyncio liveness observation."""

from __future__ import annotations

import ast
import asyncio
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest


def _load_probe_module():
    """Load the standalone liveness probe without executing a child process.

    Returns:
        The loaded liveness probe module.
    """
    script = (
        Path(__file__).parents[2] / "scripts" / "base_runtime_async_liveness_probe.py"
    )
    specification = importlib.util.spec_from_file_location(
        "base_runtime_async_liveness_probe", script
    )
    assert specification is not None
    assert specification.loader is not None
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


def _sample(signature: str, **overrides):
    """Build one safe synthetic observer sample.

    Args:
        signature: A redacted startup signature.
        **overrides: Safe observer fields to override.

    Returns:
        A complete synthetic sample.
    """
    result = {
        "event_loop_running": True,
        "asyncio_task_count": 2,
        "pending_task_count": 2,
        "listener_task_exists": False,
        "listener_task_pending": False,
        "listener_task_done": False,
        "listener_task_cancelled": False,
        "listener_task_exception_present": False,
        "platform_initialization_task_exists": True,
        "platform_initialization_task_pending": False,
        "listener_6199_seen": False,
        "onebot_connected_current": False,
        "main_thread_module_family": "EVENT_LOOP",
        "main_thread_frame_basename": "base_runtime_async_liveness_probe.py",
        "main_thread_function_name": "_sample",
        "startup_signature_hash": signature,
    }
    result.update(overrides)
    return result


def test_observer_is_disabled_without_marker(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure ordinary runs do not create an observer."""
    probe = _load_probe_module()
    monkeypatch.delenv(probe.MARKER, raising=False)
    monkeypatch.delenv(probe.RESULT_PATH_ENV, raising=False)

    assert probe.BaseRuntimeStartupLivenessObserver.create_if_enabled() is None


def test_observer_is_created_only_with_marker_and_safe_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Create the observer inside a test event-loop context only when marked."""
    probe = _load_probe_module()
    monkeypatch.setenv(probe.MARKER, "1")
    monkeypatch.setenv(probe.RESULT_PATH_ENV, str(tmp_path / "samples.json"))
    monkeypatch.setenv(probe.ATTACHMENT_PATH_ENV, str(tmp_path / "attachment.json"))

    async def create_observer() -> None:
        assert probe.BaseRuntimeStartupLivenessObserver.create_if_enabled() is not None

    asyncio.run(create_observer())


@pytest.mark.asyncio
async def test_sample_uses_current_process_listener_state(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Read listener and session facts at sample time rather than hard-code them."""
    probe = _load_probe_module()
    monkeypatch.setattr(probe, "_current_process_listener_state", lambda: (True, True))
    observer = probe.BaseRuntimeStartupLivenessObserver(
        tmp_path / "samples.json", tmp_path / "attachment.json"
    )

    sample = observer._sample(1, 5)

    assert sample["listener_6199_seen"] is True
    assert sample["onebot_connected_current"] is True


def test_inline_core_lifecycle_initialization_is_recognized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Treat the production inline CoreLifecycle await chain as real init work."""
    probe = _load_probe_module()
    frame = SimpleNamespace(
        f_code=SimpleNamespace(co_filename="private.py", co_name="initialize")
    )
    coroutine = SimpleNamespace(
        cr_frame=frame, cr_await=None, gi_yieldfrom=None, ag_await=None
    )
    task = SimpleNamespace(get_coro=lambda: coroutine)
    monkeypatch.setattr(probe, "_module_family", lambda _: "CORE_LIFECYCLE")

    assert probe._task_owns_platform_initialization(task) is True


def test_rendering_does_not_include_task_repr_or_private_values() -> None:
    """Verify fixed output excludes task parameters, messages, and addresses."""
    probe = _load_probe_module()
    evidence = {
        "process_created": True,
        "main_entry_reached": True,
        **probe.summarize_samples([_sample("a"), _sample("a"), _sample("a")]),
        "onebot_connected_current": False,
        "sensitive_plaintext_emitted": False,
        "raw_artifacts_deleted": True,
        "cleanup_complete": True,
        "runtime_authorization_created": False,
        "activation_request_created": False,
        "real_sender_call_count": 0,
        "real_platform_send_count": 0,
        "real_outbound_count": 0,
        "private_task": "token=private-value wss://private.invalid",
    }

    rendered = probe._render(evidence)

    assert "private-value" not in rendered
    assert "private.invalid" not in rendered
    assert "private_task" not in rendered


def test_equal_signatures_classify_stall() -> None:
    """Classify three unchanged no-listener samples as a startup stall."""
    probe = _load_probe_module()
    result = probe.summarize_samples(
        [_sample("same"), _sample("same"), _sample("same")]
    )

    assert result["startup_progress_observed"] is False
    assert result["startup_stalled"] is True
    assert result["failure_class"] == "BASE_RUNTIME_STARTUP_STALL_CONFIRMED"


def test_changed_signatures_classify_startup_progress() -> None:
    """Avoid a stall conclusion while real task structure changes."""
    probe = _load_probe_module()
    result = probe.summarize_samples([_sample("a"), _sample("b"), _sample("c")])

    assert result["startup_progress_observed"] is True
    assert result["startup_stalled"] is False
    assert result["failure_class"] == "EVENT_LOOP_RUNNING_STARTUP_PROGRESSING"


def test_missing_platform_initialization_task_has_fixed_classification() -> None:
    """Classify lack of a real platform initialization task."""
    probe = _load_probe_module()
    samples = [_sample("same", platform_initialization_task_exists=False)] * 3

    assert (
        probe.summarize_samples(samples)["failure_class"]
        == "PLATFORM_INITIALIZATION_TASK_NOT_CREATED"
    )


def test_pending_platform_initialization_stall_has_fixed_classification() -> None:
    """Classify unchanged pending platform initialization as stalled."""
    probe = _load_probe_module()
    samples = [_sample("same", platform_initialization_task_pending=True)] * 3

    assert (
        probe.summarize_samples(samples)["failure_class"]
        == "PLATFORM_INITIALIZATION_STALLED"
    )


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        (
            {"listener_task_exists": True, "listener_task_pending": True},
            "LISTENER_TASK_WAITING",
        ),
        (
            {"listener_task_exists": True, "listener_task_done": True},
            "LISTENER_TASK_RETURNED_WITHOUT_BIND",
        ),
        (
            {
                "listener_task_exists": True,
                "listener_task_done": True,
                "listener_task_exception_present": True,
            },
            "LISTENER_TASK_FAILED",
        ),
    ],
)
def test_listener_task_states_have_fixed_classification(
    overrides, expected: str
) -> None:
    """Classify listener states without exposing task exceptions.

    Args:
        overrides: Safe listener-state fields.
        expected: Expected fixed failure enum.
    """
    probe = _load_probe_module()
    result = probe.summarize_samples([_sample("same", **overrides)] * 3)

    assert result["failure_class"] == expected


@pytest.mark.asyncio
async def test_task_frame_metadata_excludes_parameters_and_source_lines() -> None:
    """Read only frame identifiers from a real pending asyncio task."""
    probe = _load_probe_module()
    private_value = "token=private-value"

    async def pending_task(value: str) -> None:
        await asyncio.sleep(1)

    task = asyncio.create_task(pending_task(private_value))
    try:
        frames = probe._coroutine_frames(task)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    rendered = str(frames)
    assert "private-value" not in rendered
    assert "token=" not in rendered


def test_cleanup_removes_only_owned_directory(tmp_path: Path) -> None:
    """Ensure cleanup cannot remove sibling evidence."""
    probe = _load_probe_module()
    owned = tmp_path / "owned"
    sibling = tmp_path / "sibling.txt"
    owned.mkdir()
    (owned / "stdout.raw").write_text("private", encoding="utf-8")
    (owned / "stderr.raw").write_text("private", encoding="utf-8")
    sibling.write_text("keep", encoding="utf-8")

    raw_deleted, cleanup_complete = probe._cleanup(owned)

    assert raw_deleted is True
    assert cleanup_complete is True
    assert sibling.read_text(encoding="utf-8") == "keep"


def test_real_entry_loads_observer_only_under_the_marker() -> None:
    """Keep the production import and task creation behind the diagnostic marker."""
    source = (Path(__file__).parents[2] / "main.py").read_text(encoding="utf-8")

    assert 'os.environ.get("ASTRBOT_BASE_RUNTIME_LIVENESS_PROBE") == "1"' in source
    assert "asyncio.get_running_loop()" in source
    assert "observer_module.start_if_enabled" in source
    assert source.count("asyncio.run(main_async(") == 1


@pytest.mark.asyncio
async def test_start_creates_observer_in_the_current_loop(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Create the observer task on the loop supplied by the production entry."""
    probe = _load_probe_module()
    monkeypatch.setenv(probe.MARKER, "1")
    monkeypatch.setenv(probe.RESULT_PATH_ENV, str(tmp_path / "samples.json"))
    monkeypatch.setenv(probe.ATTACHMENT_PATH_ENV, str(tmp_path / "attachment.json"))
    loop = asyncio.get_running_loop()

    task = probe.start_if_enabled(loop)
    assert task is not None
    attachment = __import__("json").loads(
        (tmp_path / "attachment.json").read_text(encoding="utf-8")
    )
    assert attachment == {
        "observer_attached_to_running_loop": True,
        "observer_task_created": True,
        "observer_loop_identity_matches_runtime": True,
    }
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_observer_task_failure_is_consumed_without_sensitive_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    """Contain an observer task failure without affecting normal loop work."""
    probe = _load_probe_module()
    secret = "token=observer-test-secret"
    monkeypatch.setenv(probe.MARKER, "1")
    monkeypatch.setenv(probe.RESULT_PATH_ENV, str(tmp_path / "samples.json"))
    monkeypatch.setenv(probe.ATTACHMENT_PATH_ENV, str(tmp_path / "attachment.json"))

    class FailingObserver:
        """Provide a marker-gated observer that fails with private text."""

        async def capture(self) -> None:
            raise RuntimeError(secret)

        def record_attachment(self, loop: asyncio.AbstractEventLoop) -> bool:
            return True

    monkeypatch.setattr(
        probe.BaseRuntimeStartupLivenessObserver,
        "create_if_enabled",
        classmethod(lambda cls: FailingObserver()),
    )
    task = probe.start_if_enabled(asyncio.get_running_loop())
    assert task is not None

    async def normal_runtime() -> str:
        return "continued"

    assert await normal_runtime() == "continued"
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    captured = capsys.readouterr()
    assert secret not in captured.out
    assert secret not in captured.err
    assert task not in probe._ACTIVE_OBSERVER_TASKS


@pytest.mark.asyncio
async def test_observer_task_creation_failure_does_not_block_normal_runtime(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Close the observer coroutine when task creation is unavailable."""
    probe = _load_probe_module()
    monkeypatch.setenv(probe.MARKER, "1")
    monkeypatch.setenv(probe.RESULT_PATH_ENV, str(tmp_path / "samples.json"))
    monkeypatch.setenv(probe.ATTACHMENT_PATH_ENV, str(tmp_path / "attachment.json"))
    monkeypatch.setattr(
        probe.asyncio,
        "create_task",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("blocked")),
    )

    assert probe.start_if_enabled(asyncio.get_running_loop()) is None

    async def normal_runtime() -> str:
        return "continued"

    assert await normal_runtime() == "continued"


@pytest.mark.asyncio
async def test_failed_observed_task_remains_unretrieved_after_sampling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Preserve a non-observer task's normal exception-reporting state."""
    probe = _load_probe_module()
    monkeypatch.setattr(
        probe, "_current_process_listener_state", lambda: (False, False)
    )

    async def failing_runtime_task() -> None:
        raise RuntimeError("runtime-task-test-secret")

    task = asyncio.create_task(failing_runtime_task())
    await asyncio.sleep(0)
    try:
        assert probe._task_failed_without_retrieval(task) is True
        assert task._log_traceback is True
    finally:
        task.exception()


def test_main_runtime_start_is_outside_observer_failure_handler() -> None:
    """Prove the marker-only handler cannot swallow Lifecycle startup errors."""
    source = (Path(__file__).parents[2] / "main.py").read_text(encoding="utf-8")
    module = ast.parse(source)
    main_async = next(
        node
        for node in module.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "main_async"
    )
    observer_try = next(
        node for node in ast.walk(main_async) if isinstance(node, ast.Try)
    )
    runtime_await = next(
        node
        for node in ast.walk(main_async)
        if isinstance(node, ast.Await)
        and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Attribute)
        and node.value.func.attr == "start"
    )

    assert runtime_await.lineno > observer_try.end_lineno
    assert "except Exception:" in source
