import asyncio
import hashlib
import math
import random
from collections.abc import AsyncGenerator

import astrbot.core.message.components as Comp
from astrbot.core import logger
from astrbot.core.agent.claim_context import (
    CLAIM_CONTEXT_TRANSPORT_KEY,
    DeliverySurface,
)
from astrbot.core.agent.route_execution_outcome import get_route_execution_outcome
from astrbot.core.agent.route_execution_plan import (
    RoutePlanState,
    get_route_execution_plan,
)
from astrbot.core.agent.stream_controller import StreamController, StreamSignal
from astrbot.core.agent.stream_delivery import (
    cancel_stream,
    complete_stream,
    execute_stream_chunk,
    fail_stream,
)
from astrbot.core.agent.terminal_delivery import execute_terminal_delivery
from astrbot.core.message.components import BaseMessageComponent, ComponentType
from astrbot.core.message.message_event_result import MessageChain, ResultContentType
from astrbot.core.operations.native_search_trace import native_search_trace
from astrbot.core.platform.astr_message_event import AstrMessageEvent
from astrbot.core.star.star_handler import EventType
from astrbot.core.utils.path_util import path_Mapping

from ..context import PipelineContext, call_event_hook
from ..stage import Stage, register_stage


@register_stage
class RespondStage(Stage):
    # 组件类型到其非空判断函数的映射
    _component_validators = {
        Comp.Plain: lambda comp: bool(
            comp.text and comp.text.strip(),
        ),  # 纯文本消息需要strip
        Comp.Face: lambda comp: comp.id is not None,  # QQ表情
        Comp.Record: lambda comp: bool(comp.file),  # 语音
        Comp.Video: lambda comp: bool(comp.file),  # 视频
        Comp.At: lambda comp: bool(comp.qq) or bool(comp.name),  # @
        Comp.Image: lambda comp: bool(comp.file),  # 图片
        Comp.Reply: lambda comp: bool(comp.id) and comp.sender_id is not None,  # 回复
        Comp.Poke: lambda comp: comp.target_id() is not None,  # 戳一戳
        Comp.Node: lambda comp: bool(comp.content),  # 转发节点
        Comp.Nodes: lambda comp: bool(comp.nodes),  # 多个转发节点
        Comp.File: lambda comp: bool(comp.file_ or comp.url),
        Comp.Json: lambda comp: bool(comp.data),  # Json 卡片
        Comp.Share: lambda comp: bool(comp.url) or bool(comp.title),
        Comp.Music: lambda comp: (
            (comp.id and comp._type and comp._type != "custom")
            or (comp._type == "custom" and comp.url and comp.audio and comp.title)
        ),  # 音乐分享
        Comp.Forward: lambda comp: bool(comp.id),  # 合并转发
        Comp.Location: lambda comp: bool(
            comp.lat is not None and comp.lon is not None
        ),  # 位置
        Comp.Contact: lambda comp: bool(comp._type and comp.id),  # 推荐好友 or 群
        Comp.Shake: lambda _: True,  # 窗口抖动（戳一戳）
        Comp.Dice: lambda _: True,  # 掷骰子魔法表情
        Comp.RPS: lambda _: True,  # 猜拳魔法表情
        Comp.Unknown: lambda comp: bool(comp.text and comp.text.strip()),
    }

    async def initialize(self, ctx: PipelineContext) -> None:
        self.ctx = ctx
        self.config = ctx.astrbot_config
        self.platform_settings: dict = self.config.get("platform_settings", {})

        self.reply_with_mention = ctx.astrbot_config["platform_settings"][
            "reply_with_mention"
        ]
        self.reply_with_quote = ctx.astrbot_config["platform_settings"][
            "reply_with_quote"
        ]

        # 分段回复
        self.enable_seg: bool = ctx.astrbot_config["platform_settings"][
            "segmented_reply"
        ]["enable"]
        self.only_llm_result = ctx.astrbot_config["platform_settings"][
            "segmented_reply"
        ]["only_llm_result"]

        self.interval_method = ctx.astrbot_config["platform_settings"][
            "segmented_reply"
        ]["interval_method"]
        self.log_base = float(
            ctx.astrbot_config["platform_settings"]["segmented_reply"]["log_base"],
        )
        self.interval = [1.5, 3.5]
        if self.enable_seg:
            interval_str: str = ctx.astrbot_config["platform_settings"][
                "segmented_reply"
            ]["interval"]
            interval_str_ls = interval_str.replace(" ", "").split(",")
            try:
                self.interval = [float(t) for t in interval_str_ls]
            except BaseException as e:
                logger.error(f"解析分段回复的间隔时间失败。{e}")
            logger.info(f"分段回复间隔时间：{self.interval}")

    async def _word_cnt(self, text: str) -> int:
        """分段回复 统计字数"""
        if all(ord(c) < 128 for c in text):
            word_count = len(text.split())
        else:
            word_count = len([c for c in text if c.isalnum()])
        return word_count

    async def _calc_comp_interval(self, comp: BaseMessageComponent) -> float:
        """分段回复 计算间隔时间"""
        if self.interval_method == "log":
            if isinstance(comp, Comp.Plain):
                wc = await self._word_cnt(comp.text)
                i = math.log(wc + 1, self.log_base)
                return random.uniform(i, i + 0.5)
            return random.uniform(1, 1.75)
        # random
        return random.uniform(self.interval[0], self.interval[1])

    async def _send_terminal_chain(
        self,
        event: AstrMessageEvent,
        chain: MessageChain,
        *,
        segment_index: int | None,
        segment_count: int | None,
    ) -> None:
        """Send a normal reply, reserving SHADOW delivery for a Canary request.

        Args:
            event: Current message event.
            chain: One already-derived non-stream terminal chain.
            segment_index: Optional segment position for the legacy path.
            segment_count: Optional total segment count for the legacy path.
        """

        route_plan, route_reason = get_route_execution_plan(event)
        route_outcome = get_route_execution_outcome(event)
        routed_delivery = route_plan is not None and route_plan.lifecycle_state is RoutePlanState.CONSUMED
        if route_plan is not None and not routed_delivery:
            logger.error("ROUTE_PLAN_DELIVERY_REJECTED reason=%s", route_reason or "ROUTE_PLAN_INVALID_STATE")
            event.clear_result()
            return
        if routed_delivery and event.get_extra("delivery_committed", False):
            native_search_trace("POST_TERMINAL_SEND_REJECTED", event, rejection_point="RESPOND_STAGE_ROUTED")
            event.clear_result()
            return
        native_control = event.get_extra("native_search_control", {})
        native_terminal_state = (
            native_control.get("state") if isinstance(native_control, dict) else None
        )
        if event.get_extra("native_search_terminal_committed", False) or (
            native_terminal_state in {"COMPLETED", "CONSUMED"}
        ):
            native_search_trace(
                "POST_TERMINAL_SEND_REJECTED",
                event,
                rejection_point="RESPOND_STAGE",
                visible_send_count=int(event.get_extra("visible_send_count", 0) or 0),
            )
            event.clear_result()
            return
        exact_reply_contract = event.get_extra("exact_reply_contract", None)
        if isinstance(exact_reply_contract, dict):
            expected_text = str(exact_reply_contract.get("expected_text", "") or "")
            if not expected_text:
                logger.error("Rejected an empty exact reply contract.")
                return
            chain = MessageChain().message(expected_text)
            event.set_extra("exact_reply_terminal_transform", "SINGLE_PLAIN")
        claim_response_bundle = getattr(event, "claim_visible_response_bundle", None)
        if callable(claim_response_bundle):
            if not claim_response_bundle():
                logger.warning(
                    "Suppressed a second visible response bundle for the current event."
                )
                return
            event.set_extra("agent_response_bundle_claimed", True)
        request = event.build_terminal_delivery_request(chain)
        # An Agent ClaimContext accompanies ordinary Runner output as evidence
        # metadata.  It is not itself an authorization to divert a normal
        # passive reply into Gate 3B2's no-I/O SHADOW state machine.  The
        # Canary runtime is the only producer of an explicit canary context.
        if request is not None and request.canary_context is not None:
            result = await execute_terminal_delivery(
                request,
                event.get_terminal_delivery_ledger(),
            )
            logger.info(
                "Gate 3B2 SHADOW terminal delivery result: %s",
                result.status,
            )
            return
        routed_reserved = False
        if routed_delivery:
            routed_reserved = event.reserve_visible_delivery()
            if not routed_reserved:
                native_search_trace("POST_TERMINAL_SEND_REJECTED", event, rejection_point="RESPOND_STAGE_RESERVE")
                event.clear_result()
                return
        with event.agent_delivery_scope(
            DeliverySurface.TERMINAL_RESPONSE,
            segment_index=segment_index,
            segment_count=segment_count,
        ):
            native_search_trace(
                "NATIVE_REPLY_SEND_BEGIN",
                event,
                send_attempted=True,
                visible_send_count_before=0,
            )
            try:
                await event.send(chain)
            except Exception as exc:  # noqa: BLE001
                native_search_trace(
                    "NATIVE_REPLY_SEND_END",
                    event,
                    send_attempted=True,
                    send_succeeded=False,
                    platform_message_id_present=False,
                    visible_send_count_after=0,
                    unbound_outbound_count=0,
                    exception_type=type(exc).__name__,
                )
                raise
            if routed_delivery:
                if not event.commit_visible_delivery():
                    event.release_visible_delivery()
                    raise RuntimeError("POST_TERMINAL_SECOND_SEND_COMMIT_REJECTED")
                event.set_extra("route_delivery_committed", True)
                if route_outcome is not None:
                    event.set_extra("route_delivery_outcome_correlation", route_outcome.correlation_metadata())
                event.set_extra("event_terminal_state", "COMPLETED")
                event.stop_event()
                native_search_trace(
                    "EVENT_TERMINAL",
                    event,
                    terminal_state="COMPLETED",
                    route_plan_id=route_plan.plan_id,
                    delivery_committed=True,
                )
            native_search_trace(
                "NATIVE_REPLY_SEND_END",
                event,
                send_attempted=True,
                send_succeeded=True,
                platform_message_id_present=False,
                visible_send_count_after=1,
                unbound_outbound_count=0,
            )
            native_search_trace(
                "NATIVE_TERMINAL",
                event,
                terminal_state="REPLY_SENT",
                state_before="COMPLETED",
                state_after="CONSUMED",
                event_consumed=True,
                standard_pipeline_suppressed=True,
                native_request_created=True,
                native_dispatch_started=True,
                native_response_received=True,
                fallback_called=False,
                reply_send_attempted=True,
                reply_send_succeeded=True,
                exception_type="NONE",
            )

    async def _is_empty_message_chain(self, chain: list[BaseMessageComponent]) -> bool:
        """检查消息链是否为空

        Args:
            chain (list[BaseMessageComponent]): 包含消息对象的列表

        """
        if not chain:
            return True

        for comp in chain:
            comp_type = type(comp)

            # 检查组件类型是否在字典中
            if comp_type in self._component_validators:
                if self._component_validators[comp_type](comp):
                    return False

        # 如果所有组件都为空
        return True

    def is_seg_reply_required(self, event: AstrMessageEvent) -> bool:
        """检查是否需要分段回复"""
        if not self.enable_seg:
            return False
        routed_plan, _ = get_route_execution_plan(event)
        if routed_plan is not None:
            return False

        if (result := event.get_result()) is None:
            return False
        if self.only_llm_result and not result.is_model_result():
            return False

        if event.get_platform_name() in [
            "qq_official_webhook",
            "weixin_official_account",
            "dingtalk",
        ]:
            return False

        return True

    def _extract_comp(
        self,
        raw_chain: list[BaseMessageComponent],
        extract_types: set[ComponentType],
        modify_raw_chain: bool = True,
    ):
        extracted = []
        if modify_raw_chain:
            remaining = []
            for comp in raw_chain:
                if comp.type in extract_types:
                    extracted.append(comp)
                else:
                    remaining.append(comp)
            raw_chain[:] = remaining
        else:
            extracted = [comp for comp in raw_chain if comp.type in extract_types]

        return extracted

    async def process(
        self,
        event: AstrMessageEvent,
    ) -> None | AsyncGenerator[None, None]:
        result = event.get_result()
        if result is None:
            return
        if event.get_extra("agent_control_terminal_sent", False):
            logger.info(
                "Skipping normal reply stage after a verified terminal tool delivery."
            )
            event.clear_result()
            return
        if event.get_extra("_streaming_finished", False):
            # prevent some plugin make result content type to LLM_RESULT after streaming finished, lead to send again
            return
        if result.result_content_type == ResultContentType.STREAMING_FINISH:
            event.set_extra("_streaming_finished", True)
            return

        logger.info(
            f"Prepare to send - {event.get_sender_name()}/{event.get_sender_id()}: {event._outline_chain(result.chain)}",
        )

        # A terminal AgentRun may be observed by more than one pipeline hook.
        # Keep a per-event hash so the same final chain cannot be emitted twice.
        if result.chain and len(result.chain) > 0:
            chain_hash = hashlib.blake2b(
                repr(event._outline_chain(result.chain)).encode("utf-8"),
                digest_size=16,
            ).hexdigest()
            previous_hash = event.get_extra("agent_control_final_response_hash", "")
            if previous_hash == chain_hash:
                logger.warning(
                    "Skipping duplicate final Agent response for the current event."
                )
                event.clear_result()
                return
            event.set_extra("agent_control_final_response_hash", chain_hash)

        if result.result_content_type == ResultContentType.STREAMING_RESULT:
            if result.async_stream is None:
                logger.warning("async_stream 为空，跳过发送。")
                return
            # 流式结果直接交付平台适配器处理
            realtime_segmenting = (
                self.config.get("provider_settings", {}).get(
                    "unsupported_streaming_strategy",
                    "realtime_segmenting",
                )
                == "realtime_segmenting"
            )
            logger.info(f"应用流式输出({event.get_platform_id()})")

            async def controlled_stream():
                controller = StreamController(idle_timeout=15.0)
                async for frame in controller.run(result.async_stream):
                    event.set_extra("agent_stream_signal", frame.signal.value)
                    if frame.signal is StreamSignal.DELTA and frame.payload is not None:
                        yield frame.payload
                    elif frame.signal is StreamSignal.ERROR:
                        yield MessageChain().message("流式回复发生错误，请稍后重试。")
                    elif frame.signal is StreamSignal.CANCEL:
                        yield MessageChain().message("回复已取消。")

            # A validated Agent Run is handled by the Gate 3B3 pure SHADOW
            # boundary.  It deliberately consumes frames without calling the
            # platform streaming API; ordinary unbound responses keep the
            # pre-existing adapter path below.
            if event.get_extra(CLAIM_CONTEXT_TRANSPORT_KEY) is not None:
                sequence = 0
                stream_identity = None
                stream_failed = False
                controller = StreamController(idle_timeout=15.0)
                async for frame in controller.run(result.async_stream):
                    event.set_extra("agent_stream_signal", frame.signal.value)
                    if frame.signal is StreamSignal.DELTA and frame.payload is not None:
                        request = event.build_stream_chunk_delivery_request(
                            frame.payload, sequence
                        )
                        if request is None:
                            logger.warning("Gate 3B3 rejected an unowned stream chunk.")
                            break
                        stream_identity = request.identity
                        outcome = execute_stream_chunk(
                            request, event.get_stream_delivery_ledger()
                        )
                        logger.info(
                            "Gate 3B3 SHADOW stream chunk result: %s", outcome.status
                        )
                        if outcome.status.value == "ACCEPTED":
                            sequence += 1
                    elif (
                        frame.signal is StreamSignal.CANCEL
                        and stream_identity is not None
                    ):
                        cancel_stream(
                            stream_identity, event.get_stream_delivery_ledger()
                        )
                    elif frame.signal is StreamSignal.ERROR:
                        logger.warning("Gate 3B3 stream controller reported an error.")
                        if stream_identity is not None:
                            fail_stream(
                                stream_identity, event.get_stream_delivery_ledger()
                            )
                            stream_failed = True
                if stream_identity is not None and not stream_failed:
                    complete_stream(stream_identity, event.get_stream_delivery_ledger())
                return

            surface = (
                DeliverySurface.LIVE_TTS_OUTPUT
                if event.consume_agent_live_tts_stream(result.async_stream)
                else DeliverySurface.STREAMING_DELTA
            )
            with event.agent_delivery_scope(surface):
                await event.send_streaming(controlled_stream(), realtime_segmenting)
            return
        if len(result.chain) > 0:
            # 检查路径映射
            if mappings := self.platform_settings.get("path_mapping", []):
                for idx, component in enumerate(result.chain):
                    if isinstance(component, Comp.File) and component.file:
                        # 支持 File 消息段的路径映射。
                        component.file = path_Mapping(mappings, component.file)
                        result.chain[idx] = component

            # 检查消息链是否为空
            try:
                if await self._is_empty_message_chain(result.chain):
                    logger.info("消息为空，跳过发送阶段")
                    return
            except Exception as e:
                logger.warning(f"空内容检查异常: {e}")

            # 将 Plain 为空的消息段移除
            result.chain = [
                comp
                for comp in result.chain
                if not (
                    isinstance(comp, Comp.Plain)
                    and (not comp.text or not comp.text.strip())
                )
            ]

            # 发送消息链
            # Record 需要强制单独发送
            need_separately = {ComponentType.Record}
            if self.is_seg_reply_required(event):
                header_comps = self._extract_comp(
                    result.chain,
                    {ComponentType.Reply, ComponentType.At},
                    modify_raw_chain=True,
                )
                if not result.chain or len(result.chain) == 0:
                    # may fix #2670
                    logger.warning(
                        f"实际消息链为空, 跳过发送阶段。header_chain: {header_comps}, actual_chain: {result.chain}",
                    )
                    return
                segment_count = len(result.chain)
                for segment_index, comp in enumerate(result.chain):
                    i = await self._calc_comp_interval(comp)
                    await asyncio.sleep(i)
                    try:
                        if comp.type in need_separately:
                            segment = result.derive([comp])
                            await self._send_terminal_chain(
                                event,
                                segment,
                                segment_index=(
                                    segment_index if segment_count > 1 else None
                                ),
                                segment_count=segment_count
                                if segment_count > 1
                                else None,
                            )
                        else:
                            segment = result.derive([*header_comps, comp])
                            await self._send_terminal_chain(
                                event,
                                segment,
                                segment_index=(
                                    segment_index if segment_count > 1 else None
                                ),
                                segment_count=segment_count
                                if segment_count > 1
                                else None,
                            )
                            header_comps.clear()
                    except Exception as e:
                        logger.error(
                            f"发送消息链失败: chain = {MessageChain([comp])}, error = {e}",
                            exc_info=True,
                        )
            else:
                if all(
                    comp.type in {ComponentType.Reply, ComponentType.At}
                    for comp in result.chain
                ):
                    # may fix #2670
                    logger.warning(
                        f"消息链全为 Reply 和 At 消息段, 跳过发送阶段。chain: {result.chain}",
                    )
                    return
                sep_comps = self._extract_comp(
                    result.chain,
                    need_separately,
                    modify_raw_chain=True,
                )
                segment_count = len(sep_comps) + (1 if result.chain else 0)
                for segment_index, comp in enumerate(sep_comps):
                    chain = result.derive([comp])
                    try:
                        await self._send_terminal_chain(
                            event,
                            chain,
                            segment_index=segment_index if segment_count > 1 else None,
                            segment_count=segment_count if segment_count > 1 else None,
                        )
                    except Exception as e:
                        logger.error(
                            f"发送消息链失败: chain = {chain}, error = {e}",
                            exc_info=True,
                        )
                chain = result.derive(result.chain)
                if result.chain and len(result.chain) > 0:
                    try:
                        await self._send_terminal_chain(
                            event,
                            chain,
                            segment_index=len(sep_comps) if sep_comps else None,
                            segment_count=segment_count if sep_comps else None,
                        )
                    except Exception as e:
                        logger.error(
                            f"发送消息链失败: chain = {chain}, error = {e}",
                            exc_info=True,
                        )

        if await call_event_hook(event, EventType.OnAfterMessageSentEvent):
            return

        event.clear_result()
