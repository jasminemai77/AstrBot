"""Astrbot 核心生命周期管理类, 负责管理 AstrBot 的启动、停止、重启等操作.

该类负责初始化各个组件, 包括 ProviderManager、PlatformManager、ConversationManager、PluginManager、PipelineScheduler、EventBus等。
该类还负责加载和执行插件, 以及处理事件总线的分发。

工作流程:
1. 初始化所有组件
2. 启动事件总线和任务, 所有任务都在这里运行
3. 执行启动完成事件钩子
"""

import asyncio
import hashlib
import os
import threading
import time
import traceback
from asyncio import Queue
from pathlib import Path

from astrbot.api import logger, sp
from astrbot.core import LogBroker, LogManager
from astrbot.core.agent.canary_activation_file import CanaryActivationFileTransport
from astrbot.core.agent.canary_runtime_path import (
    CanaryRuntimePath,
    resolve_private_canary_target,
)
from astrbot.core.astrbot_config_mgr import AstrBotConfigManager
from astrbot.core.config.default import VERSION
from astrbot.core.conversation_mgr import ConversationManager
from astrbot.core.cron import CronJobManager
from astrbot.core.db import BaseDatabase
from astrbot.core.knowledge_base.kb_mgr import KnowledgeBaseManager
from astrbot.core.operations.bounded_agent_response_provider import (
    BoundedAgentResponseProvider,
)
from astrbot.core.operations.explicit_whitelist_wake_ingress import (
    ExplicitWhitelistWakeIngress,
)
from astrbot.core.operations.frozen_campaign_contract_authority import (
    FrozenCampaignContractAuthority,
)
from astrbot.core.operations.limited_campaign_activation_service import (
    LimitedCampaignActivationService,
)
from astrbot.core.operations.limited_campaign_runtime import (
    LimitedCampaignActivationCoordinator,
    LimitedCampaignClaimCoordinator,
    LimitedCampaignRuntimePath,
)
from astrbot.core.operations.mode_controller import get_operational_mode_controller
from astrbot.core.operations.safe_config_loader import compute_private_target_hash
from astrbot.core.operations.startup_stage_recorder import get_startup_stage_recorder
from astrbot.core.persona_mgr import PersonaManager
from astrbot.core.pipeline.scheduler import PipelineContext, PipelineScheduler
from astrbot.core.platform.controlled_outbound_sender import ControlledOutboundSender
from astrbot.core.platform.manager import PlatformManager
from astrbot.core.platform_message_history_mgr import PlatformMessageHistoryManager
from astrbot.core.provider.manager import ProviderManager
from astrbot.core.star.context import Context
from astrbot.core.star.star_handler import EventType, star_handlers_registry, star_map
from astrbot.core.star.star_manager import PluginManager
from astrbot.core.subagent_orchestrator import SubAgentOrchestrator
from astrbot.core.umop_config_router import UmopConfigRouter
from astrbot.core.updator import AstrBotUpdator
from astrbot.core.utils.llm_metadata import update_llm_metadata
from astrbot.core.utils.migra_helper import migra
from astrbot.core.utils.temp_dir_cleaner import TempDirCleaner

from . import astrbot_config, html_renderer
from .event_bus import EventBus


class AstrBotCoreLifecycle:
    """AstrBot 核心生命周期管理类, 负责管理 AstrBot 的启动、停止、重启等操作.

    该类负责初始化各个组件, 包括 ProviderManager、PlatformManager、ConversationManager、PluginManager、PipelineScheduler、
    EventBus 等。
    该类还负责加载和执行插件, 以及处理事件总线的分发。
    """

    def __init__(self, log_broker: LogBroker, db: BaseDatabase) -> None:
        self.log_broker = log_broker  # 初始化日志代理
        self.astrbot_config = astrbot_config  # 初始化配置
        self.db = db  # 初始化数据库

        self.subagent_orchestrator: SubAgentOrchestrator | None = None
        self.cron_manager: CronJobManager | None = None
        self.temp_dir_cleaner: TempDirCleaner | None = None
        self.canary_runtime_path: CanaryRuntimePath | None = None
        self.canary_sender = None
        self.canary_activation_transport: CanaryActivationFileTransport | None = None
        self.limited_campaign_activation_coordinator: (
            LimitedCampaignActivationCoordinator | None
        ) = None
        self.limited_campaign_contract_authority: (
            FrozenCampaignContractAuthority | None
        ) = None
        self.limited_campaign_runtime_path: LimitedCampaignRuntimePath | None = None
        self.limited_campaign_controlled_sender: ControlledOutboundSender | None = None
        self.limited_campaign_activation_service: (
            LimitedCampaignActivationService | None
        ) = None
        self.explicit_whitelist_wake_ingress: ExplicitWhitelistWakeIngress | None = None
        self.bounded_agent_response_provider: BoundedAgentResponseProvider | None = None
        self.gate3d_runtime_rebind_task: asyncio.Task | None = None
        self.gate3d_binding_lock = asyncio.Lock()
        self._gate3d_runtime_rebind_event = asyncio.Event()
        self._gate3d_connection_callback_platforms: set[int] = set()
        self._gate3d_runtime_generation = 0
        self._gate3d_failed_platform = None
        self._gate3d_rebind_state = ""
        self._default_chat_provider_warning_emitted = False
        self._platform_only_mode = False

        # 设置代理
        proxy_config = self.astrbot_config.get("http_proxy", "")
        if proxy_config != "":
            os.environ["https_proxy"] = proxy_config
            os.environ["http_proxy"] = proxy_config
            logger.debug(f"Using proxy: {proxy_config}")
            # 设置 no_proxy
            no_proxy_list = self.astrbot_config.get("no_proxy", [])
            os.environ["no_proxy"] = ",".join(no_proxy_list)
        else:
            # 清空代理环境变量
            if "https_proxy" in os.environ:
                del os.environ["https_proxy"]
            if "http_proxy" in os.environ:
                del os.environ["http_proxy"]
            if "no_proxy" in os.environ:
                del os.environ["no_proxy"]
            logger.debug("HTTP proxy cleared")

    async def _init_or_reload_subagent_orchestrator(self) -> None:
        """Create (if needed) and reload the subagent orchestrator from config.

        This keeps lifecycle wiring in one place while allowing the orchestrator
        to manage enable/disable and tool registration details.
        """
        try:
            if self.subagent_orchestrator is None:
                self.subagent_orchestrator = SubAgentOrchestrator(
                    self.provider_manager.llm_tools,
                    self.persona_mgr,
                )
            await self.subagent_orchestrator.reload_from_config(
                self.astrbot_config.get("subagent_orchestrator", {}),
            )
        except Exception as e:
            logger.error(f"Subagent orchestrator init failed: {e}", exc_info=True)

    def _warn_about_unset_default_chat_provider(self) -> None:
        if self._default_chat_provider_warning_emitted:
            return

        pm = getattr(self, "provider_manager", None)
        if not pm:
            return

        providers = pm.provider_insts
        if len(providers) == 0:
            return

        provider_settings = getattr(pm, "provider_settings", None) or {}
        default_id = provider_settings.get("default_provider_id")
        fallback = pm.curr_provider_inst or providers[0]
        fallback_id = fallback.provider_config.get("id") or "unknown"

        if not default_id:
            if len(providers) <= 1:
                return
            self._default_chat_provider_warning_emitted = True
            logger.warning(
                "Detected %d enabled chat providers but `provider_settings.default_provider_id` is empty. "
                "AstrBot will use `%s` as the startup fallback chat provider. "
                "Set a default chat model in the WebUI configuration page to avoid unexpected provider switching.",
                len(providers),
                fallback_id,
            )
            return

        found = any((p.provider_config.get("id") == default_id) for p in providers)
        if not found:
            self._default_chat_provider_warning_emitted = True
            logger.warning(
                "Configured `default_provider_id` is `%s` but no enabled provider matches that ID. "
                "AstrBot will use `%s` as the fallback chat provider. "
                "Please check the WebUI configuration page.",
                default_id,
                fallback_id,
            )

    async def initialize(self) -> None:
        """初始化 AstrBot 核心生命周期管理类.

        负责初始化各个组件, 包括 ProviderManager、PlatformManager、ConversationManager、PluginManager、PipelineScheduler、EventBus、AstrBotUpdator等。
        """
        # 初始化日志代理
        logger.info("AstrBot v" + VERSION)
        if os.environ.get("TESTING", ""):
            LogManager.configure_logger(
                logger, self.astrbot_config, override_level="DEBUG"
            )
            LogManager.configure_trace_logger(self.astrbot_config)
        else:
            LogManager.configure_logger(logger, self.astrbot_config)
            LogManager.configure_trace_logger(self.astrbot_config)

        if self._platform_only_boot_enabled():
            self._platform_only_mode = True
            await self._initialize_platform_only()
            return

        await self.db.initialize()

        # Avoid contacting the remote T2I endpoint when the feature is disabled.
        # Local rendering remains available for explicitly requested cards.
        if self.astrbot_config.get("t2i", False):
            await html_renderer.initialize()

        # 初始化 UMOP 配置路由器
        self.umop_config_router = UmopConfigRouter(sp=sp)
        await self.umop_config_router.initialize()

        # 初始化 AstrBot 配置管理器
        self.astrbot_config_mgr = AstrBotConfigManager(
            default_config=self.astrbot_config,
            ucr=self.umop_config_router,
            sp=sp,
        )
        self.temp_dir_cleaner = TempDirCleaner(
            max_size_getter=lambda: self.astrbot_config_mgr.default_conf.get(
                TempDirCleaner.CONFIG_KEY,
                TempDirCleaner.DEFAULT_MAX_SIZE,
            ),
        )

        # apply migration
        try:
            await migra(
                self.db,
                self.astrbot_config_mgr,
                self.umop_config_router,
                self.astrbot_config_mgr,
            )
        except Exception as e:
            logger.error(f"AstrBot migration failed: {e!s}")
            logger.error(traceback.format_exc())

        # 初始化事件队列
        self.event_queue = Queue()

        # 初始化人格管理器
        self.persona_mgr = PersonaManager(self.db, self.astrbot_config_mgr)
        await self.persona_mgr.initialize()

        # 初始化供应商管理器
        self.provider_manager = ProviderManager(
            self.astrbot_config_mgr,
            self.db,
            self.persona_mgr,
        )

        # 初始化平台管理器
        self.platform_manager = PlatformManager(self.astrbot_config, self.event_queue)

        # 初始化对话管理器
        self.conversation_manager = ConversationManager(self.db)

        # 初始化平台消息历史管理器
        self.platform_message_history_manager = PlatformMessageHistoryManager(self.db)

        # 初始化知识库管理器
        self.kb_manager = KnowledgeBaseManager(self.provider_manager)

        # 初始化 CronJob 管理器
        self.cron_manager = CronJobManager(self.db)

        # Dynamic subagents (handoff tools) from config.
        await self._init_or_reload_subagent_orchestrator()

        # 初始化提供给插件的上下文
        self.star_context = Context(
            self.event_queue,
            self.astrbot_config,
            self.db,
            self.provider_manager,
            self.platform_manager,
            self.conversation_manager,
            self.platform_message_history_manager,
            self.persona_mgr,
            self.astrbot_config_mgr,
            self.kb_manager,
            self.cron_manager,
            self.subagent_orchestrator,
        )

        # 初始化插件管理器
        self.plugin_manager = PluginManager(self.star_context, self.astrbot_config)

        # 扫描、注册插件、实例化插件类
        await self.plugin_manager.reload()

        # 根据配置实例化各个 Provider
        self._default_chat_provider_warning_emitted = False
        await self.provider_manager.initialize()
        self._warn_about_unset_default_chat_provider()

        await self.kb_manager.initialize()

        # 初始化消息事件流水线调度器
        self.pipeline_scheduler_mapping = await self.load_pipeline_scheduler()

        # 初始化更新器
        self.astrbot_updator = AstrBotUpdator()

        # 初始化事件总线
        self.event_bus = EventBus(
            self.event_queue,
            self.pipeline_scheduler_mapping,
            self.astrbot_config_mgr,
        )

        # 记录启动时间
        self.start_time = int(time.time())

        # 初始化当前任务列表
        self.curr_tasks: list[asyncio.Task] = []

        # 根据配置实例化各个平台适配器
        recorder = get_startup_stage_recorder()
        recorder.record("S5_PLATFORM_MANAGER_INITIALIZE_STARTED", "STARTED")
        try:
            await self.platform_manager.initialize()
        except Exception:
            recorder.record(
                "S5_PLATFORM_MANAGER_INITIALIZE_STARTED",
                "FAILED",
                "PLATFORM_MANAGER_NOT_STARTED",
            )
            raise
        recorder.record("S5_PLATFORM_MANAGER_INITIALIZE_STARTED", "COMPLETED")

        self._register_gate3d_connection_callbacks()
        await self._compose_gate3d_runtime_path()
        if resolve_private_canary_target(self.astrbot_config) is not None:
            self.gate3d_runtime_rebind_task = asyncio.create_task(
                self._watch_gate3d_runtime_rebind(), name="gate3d_runtime_rebind"
            )

        # 初始化关闭控制面板的事件
        self.dashboard_shutdown_event = asyncio.Event()

        asyncio.create_task(update_llm_metadata())

    async def _initialize_platform_only(self) -> None:
        """Initialize only the configured platform adapters for a safe local boot.

        This diagnostic-only path intentionally creates no plugin, provider,
        pipeline, Gate 3D, or Gate 5B runtime components.  The adapter manager
        continues to use the normal production configuration and task creation
        semantics, so the listener is exercised without changing its contract.
        """

        self.event_queue = Queue()
        self.platform_manager = PlatformManager(self.astrbot_config, self.event_queue)
        self.curr_tasks = []
        self.dashboard_shutdown_event = asyncio.Event()
        await self.platform_manager.initialize()

    @staticmethod
    def _platform_only_boot_enabled() -> bool:
        """Return whether the explicit local platform-only diagnostic is enabled.

        Returns:
            True only for the exact opt-in environment value ``"1"``.
        """

        return os.environ.get("ASTRBOT_BASE_RUNTIME_PLATFORM_ONLY", "").strip() == "1"

    @property
    def platform_only_mode(self) -> bool:
        """Return whether this lifecycle was initialized in platform-only mode.

        Returns:
            Whether the current lifecycle bypasses non-platform startup components.
        """

        return self._platform_only_mode

    async def _compose_gate3d_runtime_path(self) -> bool:
        """Compose the Gate 3D path once when its platform is actually connected."""

        return await self._ensure_gate3d_runtime_ready()

    def _register_gate3d_connection_callbacks(self) -> None:
        """Subscribe only the current aiocqhttp instances to their ready event."""

        registered = getattr(self, "_gate3d_connection_callback_platforms", set())
        self._gate3d_connection_callback_platforms = registered
        for platform in self.platform_manager.get_insts():
            try:
                is_aiocqhttp = platform.meta().name == "aiocqhttp"
                callback_factory = getattr(platform.bot, "on_websocket_connection")
            except AttributeError:
                continue
            if not is_aiocqhttp or id(platform) in registered:
                continue

            def on_connected(_connection, expected_platform=platform) -> None:
                """Wake the lifecycle rebind observer after an existing connect event."""

                if (
                    self.platform_manager.gate3d_connected_aiocqhttp()
                    is expected_platform
                ):
                    recorder = get_startup_stage_recorder()
                    recorder.record("S11_ONEBOT_SESSION_CONNECTED", "STARTED")
                    recorder.record("S11_ONEBOT_SESSION_CONNECTED", "COMPLETED")
                    self._gate3d_runtime_rebind_event.set()

            try:
                callback_factory(on_connected)
            except (AttributeError, TypeError):
                continue
            registered.add(id(platform))

    async def _ensure_gate3d_runtime_ready(self) -> bool:
        """Serialize platform rebinding and authorization claims for Gate 3D."""

        if not hasattr(self, "gate3d_binding_lock"):
            self.gate3d_binding_lock = asyncio.Lock()
        async with self.gate3d_binding_lock:
            return await self._ensure_gate3d_runtime_ready_locked()

    async def _ensure_gate3d_runtime_ready_locked(self) -> bool:
        """Idempotently bind Gate 3D only to the current connected aiocqhttp.

        Returns:
            ``True`` only when one current Runtime Path and file transport are
            ready. A pre-connection platform remains deferred and fail-closed.
        """

        platform = self.platform_manager.gate3d_connected_aiocqhttp()
        if platform is None:
            if self.canary_runtime_path is not None:
                self._record_gate4_shadow_event("PLATFORM_DISCONNECTED")
                await self._revoke_gate3d_runtime_path_locked()
            self._gate3d_failed_platform = None
            self._log_gate3d_rebind_state("DEFERRED_PLATFORM_NOT_CONNECTED")
            return False
        if getattr(self, "_gate3d_failed_platform", None) is platform:
            self._log_gate3d_rebind_state("DEFERRED_FILE_TRANSPORT_FAILED")
            return False
        if getattr(self, "_gate3d_failed_platform", None) is not None:
            self._gate3d_failed_platform = None
        if (
            self.canary_activation_transport is not None
            and self.canary_activation_transport.error
        ):
            self._gate3d_failed_platform = platform
            await self._revoke_gate3d_runtime_path_locked()
            self._log_gate3d_rebind_state("DEFERRED_FILE_TRANSPORT_FAILED")
            return False
        if (
            self.canary_runtime_path is not None
            and self.canary_activation_transport is not None
            and self.canary_activation_transport.ready
            and self.platform_manager.is_gate3d_sender_current(self.canary_sender)
        ):
            return True
        if self.canary_runtime_path is not None:
            await self._revoke_gate3d_runtime_path_locked()
        target = resolve_private_canary_target(self.astrbot_config)
        if target is None:
            self._log_gate3d_rebind_state("DEFERRED_TARGET_NOT_READY")
            return False
        self._gate3d_runtime_generation = (
            getattr(self, "_gate3d_runtime_generation", 0) + 1
        )
        self.canary_runtime_path = CanaryRuntimePath(
            self.astrbot_config,
            self.platform_manager,
            runtime_epoch=str(self._gate3d_runtime_generation),
            transport_factory=self._create_gate3d_activation_transport,
            binding_lock=self.gate3d_binding_lock,
        )
        self._log_gate3d_rebind_state("STARTED")
        recorder = get_startup_stage_recorder()
        recorder.record("S12_GATE3D_REBIND_STARTED", "STARTED")
        recorder.record("S12_GATE3D_REBIND_STARTED", "COMPLETED")
        self.canary_sender = self.platform_manager.resolve_gate3d_frozen_canary_sender(
            target,
            self.canary_runtime_path.runtime_fingerprint,
            self.canary_runtime_path.config_fingerprint,
            target_supplier=lambda: resolve_private_canary_target(self.astrbot_config),
            runtime_fingerprint_supplier=(
                self.canary_runtime_path.current_runtime_fingerprint
            ),
            config_fingerprint_supplier=(
                self.canary_runtime_path.current_config_fingerprint
            ),
        )
        if self.canary_sender is None:
            await self._revoke_gate3d_runtime_path_locked()
            self._log_gate3d_rebind_state("DEFERRED_PLATFORM_NOT_CONNECTED")
            return False
        self.canary_runtime_path.injected_sender = self.canary_sender
        if not await self.canary_runtime_path.start():
            transport = self.canary_runtime_path.transport
            secure_result = getattr(transport, "secure_directory_result", None)
            if secure_result is not None:
                logger.error(
                    "gate3d_secure_directory=FAILED stage=%s reason=%s unsafe_write_sid_count=%s",
                    secure_result.stage,
                    secure_result.reason or "NONE",
                    secure_result.unsafe_write_sid_count,
                )
            logger.error(
                "gate3d_file_transport_start=FAILED reason=%s exception_type=%s function=%s",
                self.canary_runtime_path.transport_start_failure_reason
                or "UNEXPECTED_FILE_TRANSPORT_EXCEPTION",
                self.canary_runtime_path.transport_start_failure_exception_type
                or "None",
                self.canary_runtime_path.transport_start_failure_function or "start",
            )
            self._gate3d_failed_platform = platform
            await self._revoke_gate3d_runtime_path_locked()
            self._log_gate3d_rebind_state("DEFERRED_FILE_TRANSPORT_FAILED")
            return False
        self.canary_activation_transport = self.canary_runtime_path.transport
        secure_result = self.canary_activation_transport.secure_directory_result
        if secure_result is not None:
            logger.info(
                "gate3d_secure_directory=READY owner_sid_matches=%s current_user_write=%s unsafe_write_sid_count=%s",
                secure_result.owner_sid_matches,
                secure_result.current_user_write,
                secure_result.unsafe_write_sid_count,
            )
        logger.info("gate3d_sender_resolution=READY")
        logger.info("gate3d_runtime_path_composed=true")
        logger.info("gate3d_file_transport_worker=READY")
        logger.info("gate3d_ready_manifest=CREATED")
        recorder.record("S13_GATE3D_READY", "STARTED")
        recorder.record("S13_GATE3D_READY", "COMPLETED")
        if await self._compose_gate5b_limited_campaign_runtime_locked(
            state_path=(
                self.canary_activation_transport.runtime_dir
                / "gate5b-campaign-state.json"
            ),
            receipts_directory=(
                self.canary_activation_transport.runtime_dir / "gate5b-receipts"
            ),
            runtime_instance_hash_supplier=(
                self.canary_runtime_path.current_runtime_fingerprint
            ),
            platform_binding_hash_supplier=lambda: hashlib.sha256(
                str(id(platform)).encode()
            ).hexdigest(),
            sender_binding_hash_supplier=lambda: hashlib.sha256(
                str(id(self.canary_sender)).encode()
            ).hexdigest(),
        ):
            logger.info("gate5b_contract_authority=READY")
            recorder.record("S14_GATE5B_AUTHORITY_READY", "STARTED")
            recorder.record("S14_GATE5B_AUTHORITY_READY", "COMPLETED")
        else:
            logger.warning("gate5b_contract_authority=DEFERRED_FAIL_CLOSED")
        self._record_gate4_shadow_event("RUNTIME_STARTED")
        self._record_gate4_shadow_event("PLATFORM_CONNECTED")
        self._record_gate4_shadow_event("READY_MANIFEST_CREATED")
        recorder.record("S15_SHADOW_RUNTIME_READY", "STARTED")
        recorder.record("S15_SHADOW_RUNTIME_READY", "COMPLETED")
        return True

    def _record_gate4_shadow_event(self, event: str) -> None:
        """Persist a safe operations event without affecting platform behavior.

        Args:
            event: One allowlisted Gate 4B operational event type.
        """

        from astrbot.core.operations.shadow_events import PersistentShadowEventRecorder

        try:
            transport = getattr(self, "canary_activation_transport", None)
            runtime_directory = getattr(transport, "runtime_dir", None)
            if runtime_directory is None:
                return
            PersistentShadowEventRecorder(runtime_directory).record(
                event, f"lifecycle:{id(self)}"
            )
        except (OSError, ValueError):
            logger.error("gate4_shadow_event_persistence=FAILED event=%s", event)

    def _log_gate3d_rebind_state(self, state: str) -> None:
        """Log a sanitized rebind state only when it changes."""

        if getattr(self, "_gate3d_rebind_state", "") != state:
            self._gate3d_rebind_state = state
            if state == "DEFERRED_PLATFORM_NOT_CONNECTED":
                logger.info(
                    "gate3d_runtime_initial_bind=DEFERRED_PLATFORM_NOT_CONNECTED"
                )
            else:
                logger.info("gate3d_platform_connected_rebind=%s", state)

    async def _watch_gate3d_runtime_rebind(self) -> None:
        """Use connection callbacks promptly and polling only for revocation."""

        while True:
            await self._ensure_gate3d_runtime_ready()
            try:
                await asyncio.wait_for(
                    self._gate3d_runtime_rebind_event.wait(), timeout=0.5
                )
            except TimeoutError:
                pass
            self._gate3d_runtime_rebind_event.clear()

    def _create_gate3d_activation_transport(
        self, service, runtime_path
    ) -> CanaryActivationFileTransport:
        """Create the sole lifecycle-owned local file activation transport."""

        return CanaryActivationFileTransport(service, runtime_path)

    async def _revoke_gate3d_runtime_path(self) -> None:
        """Revoke current readiness before clearing the existing owner references."""

        async with self.gate3d_binding_lock:
            await self._revoke_gate3d_runtime_path_locked()

    async def _revoke_gate3d_runtime_path_locked(self) -> None:
        """Revoke current readiness while the lifecycle binding lock is held."""

        await self._clear_gate5b_limited_campaign_runtime_locked()
        if self.canary_runtime_path is not None:
            self._record_gate4_shadow_event("READY_MANIFEST_REVOKED")
        if self.canary_sender is not None:
            self.canary_sender.invalidate()
        if self.canary_runtime_path:
            await self.canary_runtime_path.close()
            self.canary_runtime_path = None
        self.canary_activation_transport = None
        self.canary_sender = None

    async def _compose_gate5b_limited_campaign_runtime(
        self,
        *,
        state_path: Path,
        receipts_directory: Path,
        runtime_instance_hash_supplier,
        platform_binding_hash_supplier,
        sender_binding_hash_supplier,
    ) -> bool:
        """Compose the future Gate 5B path without arming or activating it.

        Args:
            state_path: The authority-owned redacted campaign state location.
            receipts_directory: Directory reserved for terminal campaign receipts.
            runtime_instance_hash_supplier: Reads the current runtime binding hash.
            platform_binding_hash_supplier: Reads the current platform binding hash.
            sender_binding_hash_supplier: Reads the current sender binding hash.

        Returns:
            Whether the existing unique connected platform could be composed.
        """

        if not self._gate5b_composition_enabled():
            return False
        async with self.gate3d_binding_lock:
            return await self._compose_gate5b_limited_campaign_runtime_locked(
                state_path=state_path,
                receipts_directory=receipts_directory,
                runtime_instance_hash_supplier=runtime_instance_hash_supplier,
                platform_binding_hash_supplier=platform_binding_hash_supplier,
                sender_binding_hash_supplier=sender_binding_hash_supplier,
            )

    async def _compose_gate5b_limited_campaign_runtime_locked(
        self,
        *,
        state_path: Path,
        receipts_directory: Path,
        runtime_instance_hash_supplier,
        platform_binding_hash_supplier,
        sender_binding_hash_supplier,
    ) -> bool:
        """Compose the single inactive Gate 5B runtime while the binding lock holds."""

        if not self._gate5b_composition_enabled():
            return False
        if getattr(self, "limited_campaign_runtime_path", None) is not None:
            return True
        platform = self.platform_manager.gate3d_connected_aiocqhttp()
        if platform is None:
            return False
        try:
            authority = FrozenCampaignContractAuthority.load_production()
        except ValueError:
            return False
        coordinator = LimitedCampaignActivationCoordinator(authority, state_path)
        await coordinator.recover_on_startup()
        mode_controller = get_operational_mode_controller()

        def platform_binding_current_supplier() -> bool:
            """Return whether the composed platform remains the live instance."""

            return self.platform_manager.gate3d_connected_aiocqhttp() is platform

        sender = self.platform_manager.resolve_controlled_outbound_sender(
            platform,
            runtime_instance_hash_supplier=runtime_instance_hash_supplier,
            platform_binding_hash_supplier=platform_binding_hash_supplier,
            sender_binding_hash_supplier=sender_binding_hash_supplier,
            mode_controller=mode_controller,
            authority=authority,
            campaign_active_supplier=lambda: coordinator.state.value == "ACTIVE",
        )
        if sender is None:
            return False
        self.limited_campaign_contract_authority = authority
        self.limited_campaign_controlled_sender = sender
        self.limited_campaign_activation_coordinator = coordinator
        self.limited_campaign_runtime_path = LimitedCampaignRuntimePath(
            coordinator,
            LimitedCampaignClaimCoordinator(coordinator),
            sender,
            receipts_directory,
            authority,
            mode_controller,
            platform_binding_current_supplier,
        )
        self.limited_campaign_activation_service = LimitedCampaignActivationService(
            authority,
            coordinator,
            mode_controller,
            platform_binding_current_supplier=platform_binding_current_supplier,
            platform_connected_supplier=platform_binding_current_supplier,
            sender_binding_current_supplier=lambda: (
                self.limited_campaign_controlled_sender is sender
                and platform_binding_current_supplier()
            ),
            target_binding_current_supplier=lambda: (
                (target := resolve_private_canary_target(self.astrbot_config))
                is not None
                and compute_private_target_hash(target)
                == authority.expected_target_hash
            ),
            runtime_instance_current_supplier=lambda: bool(
                runtime_instance_hash_supplier()
            ),
            response_provider_ready_supplier=lambda: bool(
                self.bounded_agent_response_provider
                and self.bounded_agent_response_provider.ready
            ),
        )
        self.bounded_agent_response_provider = BoundedAgentResponseProvider(
            authority,
            provider_supplier=lambda: getattr(
                getattr(self, "provider_manager", None), "curr_provider_inst", None
            ),
            runtime_instance_hash_supplier=runtime_instance_hash_supplier,
        )
        self.explicit_whitelist_wake_ingress = ExplicitWhitelistWakeIngress(
            authority,
            self.limited_campaign_activation_service,
            self.limited_campaign_runtime_path,
            platform_supplier=lambda: (
                self.platform_manager.gate3d_connected_aiocqhttp()
            ),
            runtime_instance_hash_supplier=runtime_instance_hash_supplier,
            platform_binding_hash_supplier=platform_binding_hash_supplier,
            sender_binding_hash_supplier=sender_binding_hash_supplier,
            target_supplier=lambda: resolve_private_canary_target(self.astrbot_config),
            response_provider=self.bounded_agent_response_provider,
        )
        for scheduler in getattr(self, "pipeline_scheduler_mapping", {}).values():
            scheduler.ctx.limited_campaign_wake_ingress = (
                self.explicit_whitelist_wake_ingress
            )
        return True

    @staticmethod
    def _gate5b_composition_enabled() -> bool:
        """Return whether the explicitly opted-in Gate 5B composition is enabled.

        Missing, false, and malformed values remain disabled. This control is
        read at the production composition boundary and cannot create an
        authorization or change the operational mode.

        Returns:
            Whether the sole explicitly enabled value is present.
        """
        return os.environ.get("ASTRBOT_GATE5B_COMPOSITION_ENABLED", "").strip() == "1"

    async def _clear_gate5b_limited_campaign_runtime(self) -> None:
        """Fail closed and discard the inactive future Gate 5B composition."""

        async with self.gate3d_binding_lock:
            await self._clear_gate5b_limited_campaign_runtime_locked()

    async def _clear_gate5b_limited_campaign_runtime_locked(self) -> None:
        """Fail closed while the shared platform-binding lock is held."""

        service = getattr(self, "limited_campaign_activation_service", None)
        if service is not None:
            await service.revoke_for_binding_change()
        for scheduler in getattr(self, "pipeline_scheduler_mapping", {}).values():
            scheduler.ctx.limited_campaign_wake_ingress = None
        self.explicit_whitelist_wake_ingress = None
        self.bounded_agent_response_provider = None
        self.limited_campaign_activation_service = None
        self.limited_campaign_runtime_path = None
        self.limited_campaign_controlled_sender = None
        self.limited_campaign_activation_coordinator = None
        self.limited_campaign_contract_authority = None

    async def _close_gate3d_runtime_path(self) -> None:
        """Stop rebind observation, then revoke the current Gate 3D path."""

        task = getattr(self, "gate3d_runtime_rebind_task", None)
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self.gate3d_runtime_rebind_task = None
        event = getattr(self, "_gate3d_runtime_rebind_event", None)
        if event is not None:
            event.clear()
        await self._revoke_gate3d_runtime_path()

    def _load(self) -> None:
        """加载事件总线和任务并初始化."""
        # 创建一个异步任务来执行事件总线的 dispatch() 方法
        # dispatch是一个无限循环的协程, 从事件队列中获取事件并处理
        event_bus_task = asyncio.create_task(
            self.event_bus.dispatch(),
            name="event_bus",
        )
        cron_task = None
        if self.cron_manager:
            cron_task = asyncio.create_task(
                self.cron_manager.start(self.star_context),
                name="cron_manager",
            )
        temp_dir_cleaner_task = None
        if self.temp_dir_cleaner:
            temp_dir_cleaner_task = asyncio.create_task(
                self.temp_dir_cleaner.run(),
                name="temp_dir_cleaner",
            )

        # 把插件中注册的所有协程函数注册到事件总线中并执行
        extra_tasks = []
        for task in self.star_context._register_tasks:
            extra_tasks.append(asyncio.create_task(task, name=task.__name__))  # type: ignore

        tasks_ = [event_bus_task, *(extra_tasks if extra_tasks else [])]
        if cron_task:
            tasks_.append(cron_task)
        if temp_dir_cleaner_task:
            tasks_.append(temp_dir_cleaner_task)
        for task in tasks_:
            self.curr_tasks.append(
                asyncio.create_task(self._task_wrapper(task), name=task.get_name()),
            )

        self.start_time = int(time.time())

    async def _task_wrapper(self, task: asyncio.Task) -> None:
        """异步任务包装器, 用于处理异步任务执行中出现的各种异常.

        Args:
            task (asyncio.Task): 要执行的异步任务

        """
        try:
            await task
        except asyncio.CancelledError:
            pass  # 任务被取消, 静默处理
        except Exception as e:
            # 获取完整的异常堆栈信息, 按行分割并记录到日志中
            logger.error(f"------- 任务 {task.get_name()} 发生错误: {e}")
            for line in traceback.format_exc().split("\n"):
                logger.error(f"|    {line}")
            logger.error("-------")

    async def start(self) -> None:
        """启动 AstrBot 核心生命周期管理类.

        用load加载事件总线和任务并初始化, 执行启动完成事件钩子
        """
        if self._platform_only_mode:
            tasks = [
                platform_tasks.wrapper
                for platform_tasks in self.platform_manager._platform_tasks.values()
            ]
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            return

        self._load()
        logger.info("AstrBot started.")

        # 执行启动完成事件钩子
        handlers = star_handlers_registry.get_handlers_by_event_type(
            EventType.OnAstrBotLoadedEvent,
        )
        for handler in handlers:
            try:
                logger.info(
                    f"hook(on_astrbot_loaded) -> {star_map[handler.handler_module_path].name} - {handler.handler_name}",
                )
                await handler.handler()
            except BaseException:
                logger.error(traceback.format_exc())

        # 同时运行curr_tasks中的所有任务
        await asyncio.gather(*self.curr_tasks, return_exceptions=True)

    async def stop(self) -> None:
        """停止 AstrBot 核心生命周期管理类, 取消所有当前任务并终止各个管理器."""
        if self._platform_only_mode:
            await self.platform_manager.terminate()
            self.dashboard_shutdown_event.set()
            return

        if self.temp_dir_cleaner:
            await self.temp_dir_cleaner.stop()

        self._record_gate4_shadow_event("RUNTIME_STOPPED")
        await self._clear_gate5b_limited_campaign_runtime()
        await self._close_gate3d_runtime_path()

        # 请求停止所有正在运行的异步任务
        for task in self.curr_tasks:
            task.cancel()

        if self.cron_manager:
            await self.cron_manager.shutdown()

        for plugin in self.plugin_manager.context.get_all_stars():
            try:
                await self.plugin_manager._terminate_plugin(plugin)
            except Exception as e:
                logger.warning(traceback.format_exc())
                logger.warning(
                    f"插件 {plugin.name} 未被正常终止 {e!s}, 可能会导致资源泄露等问题。",
                )

        await self.provider_manager.terminate()
        await self.platform_manager.terminate()
        await self.kb_manager.terminate()
        self.dashboard_shutdown_event.set()

        # 再次遍历curr_tasks等待每个任务真正结束
        for task in self.curr_tasks:
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception as e:
                logger.error(f"任务 {task.get_name()} 发生错误: {e}")

        # 释放数据库引擎连接池
        try:
            await self.db.engine.dispose()
        except Exception as e:
            logger.warning(f"释放数据库引擎失败: {e}")

    async def restart(self) -> None:
        """重启 AstrBot 核心生命周期管理类, 终止各个管理器并重新加载平台实例"""
        await self.provider_manager.terminate()
        await self.platform_manager.terminate()
        await self.kb_manager.terminate()
        self.dashboard_shutdown_event.set()
        threading.Thread(
            target=self.astrbot_updator._reboot,
            name="restart",
            daemon=True,
        ).start()

    def load_platform(self) -> list[asyncio.Task]:
        """加载平台实例并返回所有平台实例的异步任务列表"""
        tasks = []
        platform_insts = self.platform_manager.get_insts()
        for platform_inst in platform_insts:
            tasks.append(
                asyncio.create_task(
                    platform_inst.run(),
                    name=f"{platform_inst.meta().id}({platform_inst.meta().name})",
                ),
            )
        return tasks

    async def load_pipeline_scheduler(self) -> dict[str, PipelineScheduler]:
        """加载消息事件流水线调度器.

        Returns:
            dict[str, PipelineScheduler]: 平台 ID 到流水线调度器的映射

        """
        mapping = {}
        for conf_id, ab_config in self.astrbot_config_mgr.confs.items():
            scheduler = PipelineScheduler(
                PipelineContext(
                    ab_config,
                    self.plugin_manager,
                    conf_id,
                    self.explicit_whitelist_wake_ingress,
                ),
                self.platform_manager,
            )
            await scheduler.initialize()
            mapping[conf_id] = scheduler
        return mapping

    async def reload_pipeline_scheduler(self, conf_id: str) -> None:
        """重新加载消息事件流水线调度器.

        Returns:
            dict[str, PipelineScheduler]: 平台 ID 到流水线调度器的映射

        """
        ab_config = self.astrbot_config_mgr.confs.get(conf_id)
        if not ab_config:
            raise ValueError(f"配置文件 {conf_id} 不存在")
        scheduler = PipelineScheduler(
            PipelineContext(
                ab_config,
                self.plugin_manager,
                conf_id,
                self.explicit_whitelist_wake_ingress,
            ),
            self.platform_manager,
        )
        await scheduler.initialize()
        self.pipeline_scheduler_mapping[conf_id] = scheduler
