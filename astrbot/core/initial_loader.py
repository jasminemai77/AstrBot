"""AstrBot 启动器，负责初始化和启动核心组件和仪表板服务器。

工作流程:
1. 初始化核心生命周期, 传递数据库和日志代理实例到核心生命周期
2. 运行核心生命周期任务和仪表板服务器
"""

import asyncio
import hashlib
import os

from astrbot.core import LogBroker, astrbot_config, logger
from astrbot.core.core_lifecycle import AstrBotCoreLifecycle
from astrbot.core.db import BaseDatabase
from astrbot.core.operations.native_search_trace import native_search_trace
from astrbot.core.operations.online_debug_production import (
    is_online_debug_production_enabled,
)
from astrbot.core.operations.startup_stage_recorder import get_startup_stage_recorder
from astrbot.dashboard.server import AstrBotDashboard


class InitialLoader:
    """AstrBot 启动器，负责初始化和启动核心组件和仪表板服务器。"""

    def __init__(self, db: BaseDatabase, log_broker: LogBroker) -> None:
        self.db = db
        self.logger = logger
        self.log_broker = log_broker
        self.webui_dir: str | None = None

    async def start(self) -> None:
        recorder = get_startup_stage_recorder()
        online_debug_production = is_online_debug_production_enabled()
        global_outbound_raw = os.environ.get("ASTRBOT_GLOBAL_OUTBOUND_DENY", "").strip()
        logger.info(
            "operation_mode=%s online_debug_production=%s "
            "global_outbound_deny=%s gate_b_lite=%s gate5b_composition=%s",
            "ONLINE_DEBUG_PRODUCTION" if online_debug_production else "STANDARD",
            online_debug_production,
            global_outbound_raw not in {"", "0"},
            os.environ.get("ASTRBOT_GATE_B_LITE_ONE_SHOT", "").strip() == "1",
            os.environ.get("ASTRBOT_GATE5B_COMPOSITION_ENABLED", "").strip() == "1",
        )
        trace_raw = os.environ.get("ASTRBOT_NATIVE_SEARCH_TRACE")
        native_provider = next(
            (
                provider
                for provider in astrbot_config.get("provider", [])
                if provider.get("gm_native_search", False)
            ),
            {},
        )
        native_search_trace(
            "RUNTIME_CONFIG",
            trace_enabled=trace_raw == "1",
            operation_mode="ONLINE_DEBUG_PRODUCTION"
            if online_debug_production
            else "STANDARD",
            online_debug_production=online_debug_production,
            global_outbound_deny=global_outbound_raw not in {"", "0"},
            native_provider_configured=bool(native_provider),
            native_provider_id_hash=(
                hashlib.sha256(str(native_provider.get("id", "")).encode()).hexdigest()[
                    :16
                ]
                if native_provider
                else "NONE"
            ),
            native_model=native_provider.get("model", "NONE")
            if native_provider
            else "NONE",
            native_endpoint_host_hash=(
                hashlib.sha256(
                    str(native_provider.get("api_base", ""))
                    .split("://")[-1]
                    .split("/")[0]
                    .encode()
                ).hexdigest()[:16]
                if native_provider.get("api_base")
                else "NONE"
            ),
            runtime_env_present=trace_raw is not None,
            runtime_env_raw_value=trace_raw if trace_raw in {"0", "1"} else "NONE",
            runtime_config_effective=trace_raw == "1",
        )
        recorder.record("S3_CORE_LIFECYCLE_CONSTRUCTED", "STARTED")
        try:
            core_lifecycle = AstrBotCoreLifecycle(self.log_broker, self.db)
        except Exception:
            recorder.record(
                "S3_CORE_LIFECYCLE_CONSTRUCTED",
                "FAILED",
                "LIFECYCLE_CONSTRUCTION_FAILED",
            )
            raise
        recorder.record("S3_CORE_LIFECYCLE_CONSTRUCTED", "COMPLETED")

        try:
            recorder.record("S4_CORE_LIFECYCLE_INITIALIZE_STARTED", "STARTED")
            await core_lifecycle.initialize()
            provider_manager = getattr(core_lifecycle, "provider_manager", None)
            native_provider_id = next(
                (
                    str(provider.get("id", ""))
                    for provider in astrbot_config.get("provider", [])
                    if provider.get("gm_native_search", False)
                ),
                "",
            )
            native_search_trace(
                "RUNTIME_CONFIG",
                native_provider_config_present=bool(native_provider_id),
                native_provider_runtime_registered=bool(
                    provider_manager
                    and native_provider_id
                    and native_provider_id in getattr(provider_manager, "inst_map", {})
                ),
                native_provider_runtime_resolvable=bool(
                    provider_manager
                    and native_provider_id
                    and native_provider_id in getattr(provider_manager, "inst_map", {})
                ),
                native_provider_registry_type=type(provider_manager).__name__
                if provider_manager
                else "NONE",
                native_provider_lookup_id=native_provider_id or "NONE",
                runtime_config_stage="POST_PROVIDER_INITIALIZE",
            )
            recorder.record("S4_CORE_LIFECYCLE_INITIALIZE_STARTED", "COMPLETED")
        except Exception as exc:
            recorder.record(
                "S4_CORE_LIFECYCLE_INITIALIZE_STARTED",
                "FAILED",
                "LIFECYCLE_INITIALIZATION_BLOCKED",
            )
            logger.critical(
                "astrbot_initialization_failed=true failure_type=%s",
                type(exc).__name__,
            )
            return

        if core_lifecycle.platform_only_mode:
            try:
                await core_lifecycle.start()
            except asyncio.CancelledError:
                logger.info("\U0001f6d1 正在关闭 AstrBot...")
                await core_lifecycle.stop()
            return

        core_task = core_lifecycle.start()

        webui_dir = self.webui_dir

        self.dashboard_server = AstrBotDashboard(
            core_lifecycle,
            self.db,
            core_lifecycle.dashboard_shutdown_event,
            webui_dir,
        )

        coro = self.dashboard_server.run()
        if coro:
            # 启动核心任务和仪表板服务器
            task = asyncio.gather(core_task, coro)
        else:
            task = core_task
        try:
            await task  # 整个AstrBot在这里运行
        except asyncio.CancelledError:
            logger.info("🌈 正在关闭 AstrBot...")
            await core_lifecycle.stop()
