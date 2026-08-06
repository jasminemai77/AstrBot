"""Tests for the platform-only InitialLoader composition boundary."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from astrbot.core.initial_loader import InitialLoader


@pytest.mark.asyncio
async def test_platform_only_skips_dashboard_and_awaits_lifecycle_start() -> None:
    """Test that platform-only startup never constructs the dashboard."""
    lifecycle = MagicMock(platform_only_mode=True)
    lifecycle.initialize = AsyncMock()
    lifecycle.start = AsyncMock()
    lifecycle.stop = AsyncMock()

    with (
        patch(
            "astrbot.core.initial_loader.AstrBotCoreLifecycle", return_value=lifecycle
        ),
        patch("astrbot.core.initial_loader.AstrBotDashboard") as dashboard,
        patch("astrbot.core.initial_loader.get_startup_stage_recorder"),
    ):
        await InitialLoader(MagicMock(), MagicMock()).start()

    lifecycle.initialize.assert_awaited_once()
    lifecycle.start.assert_awaited_once()
    lifecycle.stop.assert_not_awaited()
    dashboard.assert_not_called()


@pytest.mark.asyncio
async def test_platform_only_cancel_uses_lifecycle_stop() -> None:
    """Test that platform-only cancellation uses the existing lifecycle stop path."""
    lifecycle = MagicMock(platform_only_mode=True)
    lifecycle.initialize = AsyncMock()
    lifecycle.start = AsyncMock(side_effect=asyncio.CancelledError)
    lifecycle.stop = AsyncMock()

    with (
        patch(
            "astrbot.core.initial_loader.AstrBotCoreLifecycle", return_value=lifecycle
        ),
        patch("astrbot.core.initial_loader.AstrBotDashboard") as dashboard,
        patch("astrbot.core.initial_loader.get_startup_stage_recorder"),
    ):
        await InitialLoader(MagicMock(), MagicMock()).start()

    lifecycle.start.assert_awaited_once()
    lifecycle.stop.assert_awaited_once()
    dashboard.assert_not_called()


@pytest.mark.asyncio
async def test_normal_startup_constructs_dashboard_before_start_task_runs() -> None:
    """Test that the regular Dashboard composition remains unchanged."""
    lifecycle = MagicMock(platform_only_mode=False)
    lifecycle.initialize = AsyncMock()
    lifecycle.start = AsyncMock()
    lifecycle.dashboard_shutdown_event = MagicMock()
    dashboard_instance = MagicMock()
    dashboard_instance.run.return_value = None
    database = MagicMock()

    with (
        patch(
            "astrbot.core.initial_loader.AstrBotCoreLifecycle", return_value=lifecycle
        ),
        patch(
            "astrbot.core.initial_loader.AstrBotDashboard",
            return_value=dashboard_instance,
        ) as dashboard,
        patch("astrbot.core.initial_loader.get_startup_stage_recorder"),
    ):
        await InitialLoader(database, MagicMock()).start()

    lifecycle.initialize.assert_awaited_once()
    lifecycle.start.assert_awaited_once()
    dashboard.assert_called_once_with(
        lifecycle,
        database,
        lifecycle.dashboard_shutdown_event,
        None,
    )
