from collections.abc import AsyncGenerator

from astrbot.core import logger
from astrbot.core.platform import AstrMessageEvent
from astrbot.core.platform.sources.webchat.webchat_event import WebChatMessageEvent
from astrbot.core.platform.sources.wecom_ai_bot.wecomai_event import (
    WecomAIBotMessageEvent,
)
from astrbot.core.utils.active_event_registry import active_event_registry

from .bootstrap import ensure_builtin_stages_registered
from .context import PipelineContext
from .reply_dispatcher import (
    LegacyPipelineReplySender,
    PipelineReplyDispatcher,
)
from .stage import registered_stages
from .stage_order import STAGES_ORDER

_LEGACY_COMPATIBILITY_ADAPTERS = frozenset(
    {
        "discord",
        "dingtalk",
        "line",
        "lark",
        "kook",
        "mattermost",
        "misskey",
        "qqofficial",
        "qqofficial_webhook",
        "satori",
        "slack",
        "telegram",
        "webchat",
        "wecom",
        "wecom_ai_bot",
    "weixin_oc",
        "weixin_official_account",
        "weixin_oc",
        "qq_official",
        "qq_official_webhook",
    }
)


class PipelineScheduler:
    """管道调度器，负责调度各个阶段的执行"""

    def __init__(self, context: PipelineContext, platform_manager=None) -> None:
        ensure_builtin_stages_registered()
        registered_stages.sort(
            key=lambda x: STAGES_ORDER.index(x.__name__),
        )  # 按照顺序排序
        self.ctx = context  # 上下文对象
        if platform_manager is not None:
            platforms = platform_manager.get_insts()
            self._reply_senders = {}
            for platform in platforms:
                platform_id = platform.meta().id
                internal_sender = getattr(platform, "_pipeline_reply_sender", None)
                if platform.meta().name == "aiocqhttp":
                    if internal_sender is None:
                        raise RuntimeError("Pipeline reply sender is not configured")
                    self._reply_senders[platform_id] = internal_sender
                elif platform.meta().name in _LEGACY_COMPATIBILITY_ADAPTERS:
                    self._reply_senders[platform_id] = LegacyPipelineReplySender()
                else:
                    raise RuntimeError("Pipeline reply sender mode is not registered")
            self._reply_sender_modes = {
                platform_id: sender.mode
                for platform_id, sender in self._reply_senders.items()
            }
        else:
            self._reply_senders = {}
        self.reply_dispatcher = PipelineReplyDispatcher(
            lambda event: self._resolve_reply_sender(event, self._reply_senders)
        )
        self.ctx.reply_dispatcher = self.reply_dispatcher
        self.stages = []  # 存储阶段实例

    @staticmethod
    def _resolve_reply_sender(event, reply_senders):
        """Resolve the sender selected during Scheduler construction."""
        return reply_senders.get(event.get_platform_id())

    async def initialize(self) -> None:
        """初始化管道调度器时, 初始化所有阶段"""
        for stage_cls in registered_stages:
            stage_instance = stage_cls()  # 创建实例
            await stage_instance.initialize(self.ctx)
            self.stages.append(stage_instance)

    async def _process_stages(self, event: AstrMessageEvent, from_stage=0) -> None:
        """依次执行各个阶段

        Args:
            event (AstrMessageEvent): 事件对象
            from_stage (int): 从第几个阶段开始执行, 默认从0开始

        """
        for i in range(from_stage, len(self.stages)):
            stage = self.stages[i]  # 获取当前要执行的阶段
            # logger.debug(f"执行阶段 {stage.__class__.__name__}")
            coroutine = stage.process(
                event,
            )  # 调用阶段的process方法, 返回协程或者异步生成器

            if isinstance(coroutine, AsyncGenerator):
                # 如果返回的是异步生成器, 实现洋葱模型的核心
                async for _ in coroutine:
                    # 此处是前置处理完成后的暂停点(yield), 下面开始执行后续阶段
                    if event.is_stopped():
                        logger.debug(
                            f"阶段 {stage.__class__.__name__} 已终止事件传播。",
                        )
                        break

                    # 递归调用, 处理所有后续阶段
                    await self._process_stages(event, i + 1)

                    # 此处是后续所有阶段处理完毕后返回的点, 执行后置处理
                    if event.is_stopped():
                        logger.debug(
                            f"阶段 {stage.__class__.__name__} 已终止事件传播。",
                        )
                        break
            else:
                # 如果返回的是普通协程(不含yield的async函数), 则不进入下一层(基线条件)
                # 简单地等待它执行完成, 然后继续执行下一个阶段
                await coroutine

                if event.is_stopped():
                    logger.debug(f"阶段 {stage.__class__.__name__} 已终止事件传播。")
                    break

    async def execute(self, event: AstrMessageEvent) -> None:
        """执行 pipeline

        Args:
            event (AstrMessageEvent): 事件对象

        """
        active_event_registry.register(event)
        try:
            await self._process_stages(event)

            # 发送一个空消息, 以便于后续的处理
            if isinstance(event, WebChatMessageEvent | WecomAIBotMessageEvent):
                await event.send(None)

            logger.debug("pipeline execution completed.")
        finally:
            event.cleanup_temporary_local_files()
            active_event_registry.unregister(event)
