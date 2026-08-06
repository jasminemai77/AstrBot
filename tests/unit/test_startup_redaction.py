"""Focused startup logging redaction tests."""

from __future__ import annotations

from unittest.mock import Mock

import pytest

from astrbot.core import initial_loader
from astrbot.core.log import LogManager


@pytest.mark.asyncio
async def test_initial_loader_does_not_log_exception_object(monkeypatch) -> None:
    """A startup failure reports only a type, never a configuration repr."""

    secret = "test-token-must-not-appear"
    logger = Mock()
    recorder = Mock()

    class FailingLifecycle:
        """Raise an exception whose text simulates a sensitive dependency repr."""

        def __init__(self, *_args) -> None:
            pass

        async def initialize(self) -> None:
            raise RuntimeError(f"InitializerDeps(config={{'token': '{secret}'}})")

    monkeypatch.setattr(initial_loader, "logger", logger)
    monkeypatch.setattr(initial_loader, "AstrBotCoreLifecycle", FailingLifecycle)
    monkeypatch.setattr(initial_loader, "get_startup_stage_recorder", lambda: recorder)

    await initial_loader.InitialLoader(None, None).start()

    rendered = " ".join(map(str, logger.critical.call_args.args))
    assert "RuntimeError" in rendered
    assert secret not in rendered
    assert "InitializerDeps" not in rendered


def test_loguru_sinks_disable_diagnostic_locals(monkeypatch, tmp_path) -> None:
    """Configured sinks never request Loguru's local-variable diagnostics."""

    calls: list[dict] = []
    monkeypatch.setattr(
        "astrbot.core.log._loguru.add",
        lambda *_args, **kwargs: calls.append(kwargs) or 1,
    )

    LogManager._add_file_sink(
        file_path=str(tmp_path / "runtime.log"),
        level=20,
        max_mb=None,
        backup_count=0,
        trace=False,
    )
    LogManager._add_file_sink(
        file_path=str(tmp_path / "trace.log"),
        level=20,
        max_mb=None,
        backup_count=0,
        trace=True,
    )

    assert calls
    assert all(call.get("diagnose") is False for call in calls)
