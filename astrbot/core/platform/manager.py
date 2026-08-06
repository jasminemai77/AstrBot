import asyncio
import traceback
from asyncio import Queue
from dataclasses import dataclass

from astrbot.core import logger
from astrbot.core.config.astrbot_config import AstrBotConfig
from astrbot.core.operations.startup_stage_recorder import (
    get_startup_stage_recorder,
    is_current_process_listening_on_6199,
)
from astrbot.core.star.star_handler import EventType, star_handlers_registry, star_map
from astrbot.core.utils.webhook_utils import ensure_platform_webhook_config

from .controlled_outbound_sender import ControlledOutboundSender
from .frozen_canary_sender import FrozenCanarySender
from .platform import Platform, PlatformStatus
from .register import platform_cls_map
from .sources.webchat.webchat_adapter import WebChatAdapter


@dataclass
class PlatformTasks:
    run: asyncio.Task
    wrapper: asyncio.Task
    startup_watchdog: asyncio.Task | None = None


class PlatformManager:
    def __init__(self, config: AstrBotConfig, event_queue: Queue) -> None:
        self.platform_insts: list[Platform] = []
        """加载的 Platform 的实例"""

        self._inst_map: dict[str, dict] = {}
        self._platform_tasks: dict[str, PlatformTasks] = {}

        self.astrbot_config = config
        self.platforms_config = config["platform"]
        self.settings = config["platform_settings"]
        """NOTE: 这里是 default 的配置文件，以保证最大的兼容性；
        这个配置中的 unique_session 需要特殊处理，
        约定整个项目中对 unique_session 的引用都从 default 的配置中获取"""
        self.event_queue = event_queue

    def _is_valid_platform_id(self, platform_id: str | None) -> bool:
        if not platform_id:
            return False
        return ":" not in platform_id and "!" not in platform_id

    def _sanitize_platform_id(self, platform_id: str | None) -> tuple[str | None, bool]:
        if not platform_id:
            return platform_id, False
        sanitized = platform_id.replace(":", "_").replace("!", "_")
        return sanitized, sanitized != platform_id

    def _start_platform_task(self, task_name: str, inst: Platform) -> None:
        is_aiocqhttp = inst.meta().name == "aiocqhttp"
        recorder = get_startup_stage_recorder()
        if is_aiocqhttp:
            recorder.record("S8_AIOCQHTTP_LISTENER_TASK_CREATED", "STARTED")
        run_awaitable = inst.run()
        run_task = asyncio.create_task(
            self._run_platform_task(run_awaitable, is_aiocqhttp), name=task_name
        )
        if is_aiocqhttp:
            recorder.record("S8_AIOCQHTTP_LISTENER_TASK_CREATED", "COMPLETED")
        wrapper_task = asyncio.create_task(
            self._task_wrapper(run_task, platform=inst),
            name=f"{task_name}_wrapper",
        )
        startup_watchdog = None
        if is_aiocqhttp and recorder.enabled:
            startup_watchdog = asyncio.create_task(
                self._watch_aiocqhttp_startup_task(run_task),
                name=f"{task_name}_startup_watchdog",
            )
        self._platform_tasks[inst.client_self_id] = PlatformTasks(
            run=run_task,
            wrapper=wrapper_task,
            startup_watchdog=startup_watchdog,
        )

    async def _run_platform_task(self, run_awaitable, is_aiocqhttp: bool) -> None:
        """Begin one platform coroutine while marking its actual task entry.

        Args:
            run_awaitable: The platform coroutine created by its adapter.
            is_aiocqhttp: Whether this is the diagnostic listener task.
        """

        if is_aiocqhttp:
            get_startup_stage_recorder().record(
                "S9_AIOCQHTTP_LISTENER_BIND_STARTED", "STARTED"
            )
        await run_awaitable

    async def _watch_aiocqhttp_startup_task(self, task: asyncio.Task) -> None:
        """Observe an explicitly marked listener task without changing it.

        Args:
            task: The current aiocqhttp listener task.
        """

        recorder = get_startup_stage_recorder()
        loop = asyncio.get_running_loop()
        while not task.done():
            port_listening = is_current_process_listening_on_6199()
            recorder.record_listener_watchdog(
                task_exists=True,
                task_done=False,
                task_cancelled=False,
                task_exception_present=False,
                event_loop_running=loop.is_running(),
                port_6199_listening=port_listening,
            )
            if port_listening:
                recorder.record("S10_LISTENER_6199_BOUND", "STARTED")
                recorder.record("S10_LISTENER_6199_BOUND", "COMPLETED")
                return
            await asyncio.sleep(1)
        cancelled = task.cancelled()
        exception_present = False
        if not cancelled:
            try:
                exception_present = task.exception() is not None
            except asyncio.CancelledError:
                cancelled = True
        recorder.record_listener_watchdog(
            task_exists=True,
            task_done=True,
            task_cancelled=cancelled,
            task_exception_present=exception_present,
            event_loop_running=loop.is_running(),
            port_6199_listening=is_current_process_listening_on_6199(),
        )
        recorder.record(
            "S9_AIOCQHTTP_LISTENER_BIND_STARTED",
            "FAILED",
            "LISTENER_TASK_CANCELLED"
            if cancelled
            else "LISTENER_TASK_FAILED"
            if exception_present
            else "LISTENER_BIND_FAILED",
        )

    async def _stop_platform_task(self, client_id: str) -> None:
        tasks = self._platform_tasks.pop(client_id, None)
        if not tasks:
            return
        for task in (tasks.run, tasks.wrapper, tasks.startup_watchdog):
            if task is None:
                continue
            if not task.done():
                task.cancel()
        await asyncio.gather(
            tasks.run,
            tasks.wrapper,
            *([tasks.startup_watchdog] if tasks.startup_watchdog else []),
            return_exceptions=True,
        )

    async def _terminate_inst_and_tasks(self, inst: Platform) -> None:
        client_id = inst.client_self_id
        try:
            if getattr(inst, "terminate", None):
                try:
                    await inst.terminate()
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    logger.error(
                        "终止平台适配器失败: client_id=%s, error=%s",
                        client_id,
                        e,
                    )
                    logger.error(traceback.format_exc())
        finally:
            await self._stop_platform_task(client_id)

    async def initialize(self) -> None:
        """Initialize configured platform adapters."""

        recorder = get_startup_stage_recorder()
        recorder.record("S6_PLATFORM_CONFIGURATION_CLASSIFIED", "STARTED")
        try:
            aiocqhttp_enabled = any(
                item.get("type") == "aiocqhttp" and bool(item.get("enable"))
                for item in self.platforms_config
            )
        except (AttributeError, TypeError):
            recorder.record(
                "S6_PLATFORM_CONFIGURATION_CLASSIFIED",
                "FAILED",
                "PLATFORM_CONFIGURATION_INVALID",
            )
        else:
            recorder.record(
                "S6_PLATFORM_CONFIGURATION_CLASSIFIED",
                "COMPLETED" if aiocqhttp_enabled else "FAILED",
                None if aiocqhttp_enabled else "PLATFORM_NOT_ENABLED",
            )
        for platform in self.platforms_config:
            try:
                if ensure_platform_webhook_config(platform):
                    self.astrbot_config.save_config()
                await self.load_platform(platform)
            except Exception as e:
                logger.error(f"初始化 {platform} 平台适配器失败: {e}")

        # 网页聊天
        webchat_inst = WebChatAdapter({}, self.settings, self.event_queue)
        self.platform_insts.append(webchat_inst)
        self._start_platform_task("webchat", webchat_inst)

    async def load_platform(self, platform_config: dict) -> None:
        """实例化一个平台"""
        # 动态导入
        try:
            if not platform_config["enable"]:
                return
            platform_id = platform_config.get("id")
            if not self._is_valid_platform_id(platform_id):
                sanitized_id, changed = self._sanitize_platform_id(platform_id)
                if sanitized_id and changed:
                    logger.warning(
                        "平台 ID %r 包含非法字符 ':' 或 '!'，已替换为 %r。",
                        platform_id,
                        sanitized_id,
                    )
                    platform_config["id"] = sanitized_id
                    self.astrbot_config.save_config()
                else:
                    logger.error(
                        f"平台 ID {platform_id!r} 不能为空，跳过加载该平台适配器。",
                    )
                    return

            logger.info(
                "Loading IM platform adapter %s(%s) ...",
                platform_config["type"],
                platform_config["id"],
            )
            match platform_config["type"]:
                case "aiocqhttp":
                    from .sources.aiocqhttp.aiocqhttp_platform_adapter import (
                        AiocqhttpAdapter,  # noqa: F401
                    )
                case "qq_official":
                    from .sources.qqofficial.qqofficial_platform_adapter import (
                        QQOfficialPlatformAdapter,  # noqa: F401
                    )
                case "qq_official_webhook":
                    from .sources.qqofficial_webhook.qo_webhook_adapter import (
                        QQOfficialWebhookPlatformAdapter,  # noqa: F401
                    )
                case "lark":
                    from .sources.lark.lark_adapter import (
                        LarkPlatformAdapter,  # noqa: F401
                    )
                case "dingtalk":
                    from .sources.dingtalk.dingtalk_adapter import (
                        DingtalkPlatformAdapter,  # noqa: F401
                    )
                case "telegram":
                    from .sources.telegram.tg_adapter import (
                        TelegramPlatformAdapter,  # noqa: F401
                    )
                case "wecom":
                    from .sources.wecom.wecom_adapter import (
                        WecomPlatformAdapter,  # noqa: F401
                    )
                case "wecom_ai_bot":
                    from .sources.wecom_ai_bot.wecomai_adapter import (
                        WecomAIBotAdapter,  # noqa: F401
                    )
                case "weixin_official_account":
                    from .sources.weixin_official_account.weixin_offacc_adapter import (
                        WeixinOfficialAccountPlatformAdapter,  # noqa: F401
                    )
                case "discord":
                    from .sources.discord.discord_platform_adapter import (
                        DiscordPlatformAdapter,  # noqa: F401
                    )
                case "misskey":
                    from .sources.misskey.misskey_adapter import (
                        MisskeyPlatformAdapter,  # noqa: F401
                    )
                case "weixin_oc":
                    from .sources.weixin_oc.weixin_oc_adapter import (
                        WeixinOCAdapter,  # noqa: F401
                    )
                case "slack":
                    from .sources.slack.slack_adapter import SlackAdapter  # noqa: F401
                case "satori":
                    from .sources.satori.satori_adapter import (
                        SatoriPlatformAdapter,  # noqa: F401
                    )
                case "line":
                    from .sources.line.line_adapter import (
                        LinePlatformAdapter,  # noqa: F401
                    )
                case "kook":
                    from .sources.kook.kook_adapter import (
                        KookPlatformAdapter,  # noqa: F401
                    )
                case "mattermost":
                    from .sources.mattermost.mattermost_adapter import (
                        MattermostPlatformAdapter,  # noqa: F401
                    )
        except (ImportError, ModuleNotFoundError) as e:
            logger.error(
                f"加载平台适配器 {platform_config['type']} 失败，原因：{e}。请检查依赖库是否安装。提示：可以在 管理面板->平台日志->安装Pip库 中安装依赖库。",
            )
        except Exception as e:
            logger.error(f"加载平台适配器 {platform_config['type']} 失败，原因：{e}。")

        if platform_config["type"] not in platform_cls_map:
            logger.error(
                f"Platform adapter not found: {platform_config['type']}({platform_config['id']}).",
            )
            return
        cls_type = platform_cls_map[platform_config["type"]]
        is_aiocqhttp = platform_config["type"] == "aiocqhttp"
        recorder = get_startup_stage_recorder()
        if is_aiocqhttp:
            recorder.record("S7_AIOCQHTTP_PLATFORM_INSTANCE_CREATED", "STARTED")
        try:
            inst: Platform = cls_type(platform_config, self.settings, self.event_queue)
        except Exception:
            if is_aiocqhttp:
                recorder.record(
                    "S7_AIOCQHTTP_PLATFORM_INSTANCE_CREATED",
                    "FAILED",
                    "PLATFORM_INSTANCE_NOT_CREATED",
                )
            raise
        if is_aiocqhttp:
            recorder.record("S7_AIOCQHTTP_PLATFORM_INSTANCE_CREATED", "COMPLETED")
        self._inst_map[platform_config["id"]] = {
            "inst": inst,
            "client_id": inst.client_self_id,
        }
        self.platform_insts.append(inst)
        self._start_platform_task(
            f"platform_{platform_config['type']}_{platform_config['id']}",
            inst,
        )
        handlers = star_handlers_registry.get_handlers_by_event_type(
            EventType.OnPlatformLoadedEvent,
        )
        for handler in handlers:
            try:
                logger.info(
                    f"hook(on_platform_loaded) -> {star_map[handler.handler_module_path].name} - {handler.handler_name}",
                )
                await handler.handler()
            except Exception:
                logger.error(traceback.format_exc())

    async def _task_wrapper(
        self, task: asyncio.Task, platform: Platform | None = None
    ) -> None:
        # 设置平台状态为运行中
        if platform:
            platform.status = PlatformStatus.RUNNING

        try:
            await task
        except asyncio.CancelledError:
            if platform:
                platform.status = PlatformStatus.STOPPED
        except Exception as e:
            error_msg = str(e)
            tb_str = traceback.format_exc()
            logger.error(f"------- 任务 {task.get_name()} 发生错误: {e}")
            for line in tb_str.split("\n"):
                logger.error(f"|    {line}")
            logger.error("-------")

            # 记录错误到平台实例
            if platform:
                platform.record_error(error_msg, tb_str)

    async def reload(self, platform_config: dict) -> None:
        await self.terminate_platform(platform_config["id"])
        if platform_config["enable"]:
            await self.load_platform(platform_config)

        # 和配置文件保持同步
        config_ids = [provider["id"] for provider in self.platforms_config]
        for key in list(self._inst_map.keys()):
            if key not in config_ids:
                await self.terminate_platform(key)

    async def terminate_platform(self, platform_id: str) -> None:
        if platform_id in self._inst_map:
            logger.info(f"正在尝试终止 {platform_id} 平台适配器 ...")

            # client_id = self._inst_map.pop(platform_id, None)
            info = self._inst_map.pop(platform_id)
            client_id = info["client_id"]
            inst: Platform = info["inst"]
            try:
                self.platform_insts.remove(
                    next(
                        inst
                        for inst in self.platform_insts
                        if inst.client_self_id == client_id
                    ),
                )
            except Exception:
                logger.warning(f"可能未完全移除 {platform_id} 平台适配器")

            await self._terminate_inst_and_tasks(inst)

    async def terminate(self) -> None:
        terminated_client_ids: set[str] = set()
        for platform_id in list(self._inst_map.keys()):
            info = self._inst_map.get(platform_id)
            if info:
                terminated_client_ids.add(info["client_id"])
            await self.terminate_platform(platform_id)

        for inst in list(self.platform_insts):
            client_id = inst.client_self_id
            if client_id in terminated_client_ids:
                continue
            await self._terminate_inst_and_tasks(inst)

        self.platform_insts.clear()
        self._inst_map.clear()
        self._platform_tasks.clear()

    def get_insts(self):
        return self.platform_insts

    def resolve_gate3d_frozen_canary_sender(
        self,
        target: str,
        runtime_fingerprint: str,
        config_fingerprint: str,
        *,
        target_supplier=None,
        runtime_fingerprint_supplier=None,
        config_fingerprint_supplier=None,
    ) -> FrozenCanarySender | None:
        """Resolve one running aiocqhttp instance without sending a message."""

        platform = self.gate3d_connected_aiocqhttp()
        if platform is None:
            return None
        return FrozenCanarySender(
            self,
            platform,
            target,
            runtime_fingerprint,
            config_fingerprint,
            target_supplier or (lambda: target),
            runtime_fingerprint_supplier or (lambda: runtime_fingerprint),
            config_fingerprint_supplier or (lambda: config_fingerprint),
        )

    def resolve_controlled_outbound_sender(
        self,
        platform: Platform,
        *,
        runtime_instance_hash_supplier,
        platform_binding_hash_supplier,
        sender_binding_hash_supplier,
        mode_controller,
        authority=None,
        campaign_active_supplier=None,
    ) -> ControlledOutboundSender | None:
        """Compose the sole controlled sender for an already-owned platform.

        This resolver observes only an existing connected platform and never
        creates a connection, an adapter, a delivery request, or a message.
        """

        if platform is not self.gate3d_connected_aiocqhttp():
            return None
        return ControlledOutboundSender(
            self,
            platform,
            runtime_instance_hash_supplier=runtime_instance_hash_supplier,
            platform_binding_hash_supplier=platform_binding_hash_supplier,
            sender_binding_hash_supplier=sender_binding_hash_supplier,
            mode_controller=mode_controller,
            authority=authority,
            campaign_active_supplier=campaign_active_supplier,
        )

    def gate3d_connected_aiocqhttp(self) -> Platform | None:
        """Return the sole aiocqhttp instance only after OneBot connects.

        The adapter already owns its reverse-WebSocket client collections. This
        internal manager probe observes those existing collections without
        creating a connection, sending a message, or changing adapter code.
        """

        try:
            matches = [
                item
                for item in self.platform_insts
                if item.meta().name == "aiocqhttp"
                and item.status is PlatformStatus.RUNNING
                and (
                    bool(getattr(getattr(item, "bot", None), "_wsr_api_clients", {}))
                    or bool(
                        getattr(getattr(item, "bot", None), "_wsr_event_clients", set())
                    )
                )
            ]
        except (AttributeError, TypeError):
            return None
        return matches[0] if len(matches) == 1 else None

    def is_gate3d_sender_current(self, sender: FrozenCanarySender | None) -> bool:
        """Check whether a frozen sender still belongs to the connected instance."""

        platform = self.gate3d_connected_aiocqhttp()
        return bool(
            platform is not None
            and getattr(sender, "_manager", None) is self
            and getattr(sender, "_platform", None) is platform
        )

    def get_all_stats(self) -> dict:
        """获取所有平台的统计信息

        Returns:
            包含所有平台统计信息的字典
        """
        stats_list = []
        total_errors = 0
        running_count = 0
        error_count = 0

        for inst in self.platform_insts:
            try:
                stat = inst.get_stats()
                stats_list.append(stat)
                total_errors += stat.get("error_count", 0)
                if stat.get("status") == PlatformStatus.RUNNING.value:
                    running_count += 1
                elif stat.get("status") == PlatformStatus.ERROR.value:
                    error_count += 1
            except Exception as e:
                # 如果获取统计信息失败，记录基本信息
                logger.warning(f"获取平台统计信息失败: {e}")
                stats_list.append(
                    {
                        "id": getattr(inst, "config", {}).get("id", "unknown"),
                        "type": "unknown",
                        "status": "unknown",
                        "error_count": 0,
                        "last_error": None,
                    }
                )

        return {
            "platforms": stats_list,
            "summary": {
                "total": len(stats_list),
                "running": running_count,
                "error": error_count,
                "total_errors": total_errors,
            },
        }
