import abc
import asyncio
import contextvars
import hashlib
import os
import re
import uuid
from collections.abc import AsyncGenerator
from contextlib import contextmanager
from dataclasses import dataclass
from time import time
from typing import Any

from astrbot import logger
from astrbot.core.agent.claim_context import (
    CLAIM_CONTEXT_TRANSPORT_KEY,
    ClaimContext,
    ClaimType,
    DeliveryCandidate,
    DeliverySurface,
    ObserverStatus,
    RunIdentitySnapshot,
    payload_digest,
    validate_claim_context,
    validate_delivery_candidate,
)
from astrbot.core.agent.stream_delivery import (
    StreamChunkRequest,
    StreamDeliveryLedger,
    StreamIdentity,
)
from astrbot.core.agent.terminal_delivery import (
    TerminalDeliveryComponent,
    TerminalDeliveryLedger,
    TerminalDeliveryRequest,
    component_content_digest,
)
from astrbot.core.agent.tool import ToolSet
from astrbot.core.db.po import Conversation
from astrbot.core.message.components import (
    At,
    AtAll,
    BaseMessageComponent,
    ComponentType,
    Face,
    Forward,
    Image,
    Plain,
    Reply,
)
from astrbot.core.message.message_event_result import MessageChain, MessageEventResult
from astrbot.core.platform.message_type import MessageType
from astrbot.core.provider.entities import ProviderRequest
from astrbot.core.utils.metrics import Metric
from astrbot.core.utils.trace import TraceSpan

from .astrbot_message import AstrBotMessage, Group
from .message_session import MessageSesion, MessageSession  # noqa
from .platform_metadata import PlatformMetadata

_AGENT_DELIVERY_SCOPE: contextvars.ContextVar[
    tuple[
        int,
        DeliverySurface,
        tuple[ClaimType, ...],
        bool,
        int | None,
        int | None,
    ]
    | None
] = contextvars.ContextVar("agent_delivery_scope", default=None)

_AGENT_LIVE_TTS_STREAM_SCOPE: contextvars.ContextVar[tuple[int, object] | None] = (
    contextvars.ContextVar("agent_live_tts_stream_scope", default=None)
)
_AGENT_OUTBOUND_AUDIT_SCOPE: contextvars.ContextVar[tuple[str, str] | None] = (
    contextvars.ContextVar("agent_outbound_audit_scope", default=None)
)
_SYSTEM_NOTIFICATION_OUTBOUND_SCOPE: contextvars.ContextVar[bool] = (
    contextvars.ContextVar("system_notification_outbound_scope", default=False)
)


@dataclass(frozen=True)
class _OrdinaryNativeReplyMarker:
    """Task- and event-bound one-shot authority for one native reply send."""

    owner_task: asyncio.Task[Any]
    event_hash: str
    invocation_identity: str


_ORDINARY_NATIVE_REPLY_OUTBOUND_SCOPE: contextvars.ContextVar[
    _OrdinaryNativeReplyMarker | None
] = contextvars.ContextVar("ordinary_native_reply_outbound_scope", default=None)


def get_agent_outbound_audit_hashes() -> tuple[str, str]:
    """Return the current task's non-reversible outbound correlation hashes.

    Returns:
        Event and response-bundle hashes, or empty strings outside Agent delivery.
    """

    return _AGENT_OUTBOUND_AUDIT_SCOPE.get() or ("", "")


def is_system_notification_outbound() -> bool:
    """Return whether the current outbound action is an explicit system notice.

    Returns:
        Whether a caller deliberately classified this task-local action as a
        system notification rather than a user-event response.
    """

    return _SYSTEM_NOTIFICATION_OUTBOUND_SCOPE.get()


def is_ordinary_native_reply_outbound() -> bool:
    """Return whether the current task is sending the active ordinary reply.

    Returns:
        Whether the private RespondStage ordinary-reply marker is active.
    """

    marker = _ORDINARY_NATIVE_REPLY_OUTBOUND_SCOPE.get()
    return marker is not None and marker.owner_task is asyncio.current_task()


@contextmanager
def ordinary_native_reply_outbound_scope(event: Any):
    """Mark one task-local native ordinary reply send.

    Yields:
        None while the current RespondStage send is active.
    """

    owner_task = asyncio.current_task()
    if owner_task is None:
        raise RuntimeError("ordinary reply scope requires an active asyncio task")
    event_identity = getattr(event, "event_correlation_id", "")
    event_hash = hashlib.sha256(str(event_identity).encode("utf-8")).hexdigest()[:16]
    marker = _OrdinaryNativeReplyMarker(
        owner_task=owner_task,
        event_hash=event_hash,
        invocation_identity=uuid.uuid4().hex,
    )
    token = _ORDINARY_NATIVE_REPLY_OUTBOUND_SCOPE.set(marker)
    try:
        yield
    finally:
        _ORDINARY_NATIVE_REPLY_OUTBOUND_SCOPE.reset(token)


def consume_ordinary_native_reply_outbound(event_hash: str) -> bool:
    """Consume the current task's matching ordinary reply marker once.

    Args:
        event_hash: Current outbound audit event hash.

    Returns:
        Whether the marker matched the owner task and event and was consumed.
    """

    marker = _ORDINARY_NATIVE_REPLY_OUTBOUND_SCOPE.get()
    if (
        marker is None
        or marker.owner_task is not asyncio.current_task()
        or not event_hash
        or marker.event_hash != event_hash
    ):
        return False
    _ORDINARY_NATIVE_REPLY_OUTBOUND_SCOPE.set(None)
    return True


def is_active_ordinary_native_reply_outbound(event_hash: str) -> bool:
    """Validate the active invocation without consuming it.

    Args:
        event_hash: Current outbound audit event hash.

    Returns:
        Whether the current task holds the matching active invocation marker.
    """

    marker = _ORDINARY_NATIVE_REPLY_OUTBOUND_SCOPE.get()
    return bool(
        marker is not None
        and marker.owner_task is asyncio.current_task()
        and bool(marker.invocation_identity)
        and event_hash
        and marker.event_hash == event_hash
    )


@contextmanager
def system_notification_outbound_scope():
    """Mark one task-local outbound action as an explicit system notification.

    Yields:
        None while the explicit system-notification marker is active.
    """

    token = _SYSTEM_NOTIFICATION_OUTBOUND_SCOPE.set(True)
    try:
        yield
    finally:
        _SYSTEM_NOTIFICATION_OUTBOUND_SCOPE.reset(token)


class AstrMessageEvent(abc.ABC):
    def __init__(
        self,
        message_str: str,
        message_obj: AstrBotMessage,
        platform_meta: PlatformMetadata,
        session_id: str,
    ) -> None:
        self.message_str = message_str
        """纯文本的消息"""
        self.message_obj = message_obj
        """消息对象, AstrBotMessage。带有完整的消息结构。"""
        self.platform_meta = platform_meta
        """消息平台的信息, 其中 name 是平台的类型，如 aiocqhttp"""
        self.role = "member"
        """用户是否是管理员。如果是管理员，这里是 admin"""
        self.is_wake = False
        """是否唤醒(是否通过 WakingStage)"""
        self.is_at_or_wake_command = False
        """是否是 At 机器人或者带有唤醒词或者是私聊(插件注册的事件监听器会让 is_wake 设为 True, 但是不会让这个属性置为 True)"""
        self._extras: dict[str, Any] = {}
        self._force_stopped: bool = False
        """独立的停止标志，不依赖 _result，不会被 clear_result() 重置"""
        message_type = getattr(message_obj, "type", None)
        if not isinstance(message_type, MessageType):
            try:
                message_type = MessageType(str(message_type))
            except (ValueError, TypeError, AttributeError):
                logger.warning(
                    f"Failed to convert message type {message_obj.type!r} to MessageType. "
                    f"Falling back to FRIEND_MESSAGE."
                )
                message_type = MessageType.FRIEND_MESSAGE
        self.session = MessageSession(
            platform_name=platform_meta.id,
            message_type=message_type,
            session_id=session_id,
        )
        # self.unified_msg_origin = str(self.session)
        """统一的消息来源字符串。格式为 platform_name:message_type:session_id"""
        self._result: MessageEventResult | None = None
        correlation_material = "\x00".join(
            (
                str(platform_meta.id),
                str(message_type.value),
                str(session_id),
                str(getattr(message_obj, "message_id", "")),
            )
        )
        self._event_correlation_id = hashlib.blake2b(
            correlation_material.encode("utf-8", errors="replace"), digest_size=32
        ).hexdigest()
        """消息事件的结果"""

        self.created_at = time()
        """事件创建时间(Unix timestamp)"""
        self.trace = TraceSpan(
            name="AstrMessageEvent",
            umo=self.unified_msg_origin,
            sender_name=self.get_sender_name(),
            message_outline=self.get_message_outline(),
        )
        """用于记录事件处理的 TraceSpan 对象"""
        self.span = self.trace
        """事件级 TraceSpan(别名: span)"""

        self._has_send_oper = False
        self._send_oper_count = 0
        """在此次事件中是否有过至少一次发送消息的操作"""
        self._agent_claim_identity: RunIdentitySnapshot | None = None
        self._agent_claim_binding_id = ""
        self._agent_claim_sequence = 0
        self._agent_delivery_candidates: list[DeliveryCandidate] = []
        self._agent_terminal_delivery_ledger = TerminalDeliveryLedger()
        self._agent_stream_delivery_ledger = StreamDeliveryLedger()
        self._agent_stream_id = ""
        self.call_llm = False
        """是否在此消息事件中禁止默认的 LLM 请求"""
        self._temporary_local_files: list[str] = []
        """Temporary local files created during this event and safe to delete when it finishes."""

        self.plugins_name: list[str] | None = None
        """该事件启用的插件名称列表。None 表示所有插件都启用。空列表表示没有启用任何插件。"""

        # back_compability
        self.platform = platform_meta

    @property
    def unified_msg_origin(self) -> str:
        """统一的消息来源字符串。格式为 platform_name:message_type:session_id"""
        return str(self.session)

    @property
    def event_correlation_id(self) -> str:
        """Return the stable, non-reversible identifier for this inbound event.

        Returns:
            Digest shared by all Runner invocations for this event.
        """

        return self._event_correlation_id

    def claim_visible_response_bundle(self) -> bool:
        """Claim the event's only user-visible response bundle atomically.

        Returns:
            Whether the current Runner owns the event response bundle.
        """

        from astrbot.core.agent.evidence_store import get_agent_evidence_store

        trace_id = str(self.get_extra("agent_trace_id", "") or "")
        run_id = str(self.get_extra("agent_run_id", "") or "")
        bundle_id = str(self.get_extra("agent_response_bundle_id", "") or "")
        if not (trace_id and run_id and bundle_id):
            trace_id = f"event-{self.event_correlation_id}"
            run_id = f"event-{self.event_correlation_id}"
            bundle_id = f"bundle-{self.event_correlation_id}"
        claimed = get_agent_evidence_store().claim_response_bundle(
            event_correlation_id=self.event_correlation_id,
            bundle_id=bundle_id,
            trace_id=trace_id,
            run_id=run_id,
        )
        if claimed:
            # Native handlers can own a response without a ToolLoop Runner.
            # Persist the same binding values that agent_delivery_scope reads
            # so the final OneBot guard sees the authoritative bundle.
            self.set_extra("agent_trace_id", trace_id)
            self.set_extra("agent_run_id", run_id)
            self.set_extra("agent_response_bundle_id", bundle_id)
            self.set_extra("agent_response_bundle_claimed", True)
        return claimed

    def has_visible_response_bundle(self) -> bool:
        """Return whether this event has already claimed a visible response.

        Returns:
            Whether a response bundle is already associated with this event.
        """

        from astrbot.core.agent.evidence_store import get_agent_evidence_store

        return get_agent_evidence_store().has_response_bundle(self.event_correlation_id)

    def reserve_visible_delivery(self) -> bool:
        """Reserve this event's only in-process user-visible delivery.

        Returns:
            Whether no prior committed or in-process delivery owns the event.
        """

        if self.get_extra("delivery_committed", False) or self.get_extra(
            "visible_delivery_in_progress", False
        ):
            return False
        self.set_extra("visible_delivery_in_progress", True)
        return True

    def release_visible_delivery(self) -> None:
        """Release an unsuccessful in-process delivery reservation."""

        self.set_extra("visible_delivery_in_progress", False)

    def commit_visible_delivery(self) -> bool:
        """Irreversibly commit the event's single user-visible delivery.

        Returns:
            Whether this call made the first successful commit.
        """

        if self.get_extra("delivery_committed", False):
            return False
        count = int(self.get_extra("visible_send_count", 0) or 0)
        self.set_extra("visible_delivery_in_progress", False)
        self.set_extra("delivery_committed", True)
        self.set_extra("visible_send_count", count + 1)
        return True

    @unified_msg_origin.setter
    def unified_msg_origin(self, value: str) -> None:
        """设置统一的消息来源字符串。格式为 platform_name:message_type:session_id"""
        self.new_session = MessageSession.from_str(value)
        self.session = self.new_session

    @property
    def session_id(self) -> str:
        """用户的会话 ID。可以直接使用下面的 unified_msg_origin"""
        return self.session.session_id

    @session_id.setter
    def session_id(self, value: str) -> None:
        """设置用户的会话 ID。可以直接使用下面的 unified_msg_origin"""
        self.session.session_id = value

    def get_platform_name(self):
        """获取这个事件所属的平台的类型（如 aiocqhttp, slack, discord 等）。

        NOTE: 用户可能会同时运行多个相同类型的平台适配器。
        """
        return self.platform_meta.name

    def get_platform_id(self):
        """获取这个事件所属的平台的 ID。

        NOTE: 用户可能会同时运行多个相同类型的平台适配器，但能确定的是 ID 是唯一的。
        """
        return self.platform_meta.id

    def get_message_str(self) -> str:
        """获取消息字符串。"""
        return self.message_str

    def _outline_chain(self, chain: list[BaseMessageComponent] | None) -> str:
        if not chain:
            return ""

        parts = []
        for i in chain:
            if isinstance(i, Plain):
                parts.append(i.text)
            elif isinstance(i, Image):
                parts.append("[图片]")
            elif isinstance(i, Face):
                parts.append(f"[表情:{i.id}]")
            elif isinstance(i, At):
                parts.append(f"[At:{i.qq}]")
            elif isinstance(i, AtAll):
                parts.append("[At:全体成员]")
            elif isinstance(i, Forward):
                # 转发消息
                parts.append("[转发消息]")
            elif isinstance(i, Reply):
                # 引用回复
                if i.message_str:
                    parts.append(f"[引用消息({i.sender_nickname}: {i.message_str})]")
                else:
                    parts.append("[引用消息]")
            else:
                parts.append(f"[{i.type}]")
            parts.append(" ")
        return "".join(parts)

    def get_message_outline(self) -> str:
        """获取消息概要。

        除了文本消息外，其他消息类型会被转换为对应的占位符。如图片消息会被转换为 [图片]。
        """
        return self._outline_chain(getattr(self.message_obj, "message", None))

    def get_messages(self) -> list[BaseMessageComponent]:
        """获取消息链。"""
        return getattr(self.message_obj, "message", [])

    def get_message_type(self) -> MessageType:
        """获取消息类型。"""
        message_type = getattr(self.message_obj, "type", None)
        if isinstance(message_type, MessageType):
            return message_type
        return self.session.message_type

    def get_session_id(self) -> str:
        """获取会话id。"""
        return self.session_id

    def get_group_id(self) -> str:
        """获取群组id。如果不是群组消息，返回空字符串。"""
        return getattr(self.message_obj, "group_id", "")

    def get_self_id(self) -> str:
        """获取机器人自身的id。"""
        return getattr(self.message_obj, "self_id", "")

    def get_sender_id(self) -> str:
        """获取消息发送者的id。"""
        sender = getattr(self.message_obj, "sender", None)
        if sender and isinstance(getattr(sender, "user_id", None), str):
            return sender.user_id
        return ""

    def get_sender_name(self) -> str:
        """获取消息发送者的名称。(可能会返回空字符串)"""
        sender = getattr(self.message_obj, "sender", None)
        if not sender:
            return ""
        nickname = getattr(sender, "nickname", None)
        if nickname is None:
            return ""
        if isinstance(nickname, str):
            return nickname
        return str(nickname)

    def set_extra(self, key, value) -> None:
        """设置额外的信息。"""
        self._extras[key] = value

    def get_extra(self, key: str | None = None, default=None) -> Any:
        """获取额外的信息。"""
        if key is None:
            return self._extras
        return self._extras.get(key, default)

    def clear_extra(self) -> None:
        """清除额外的信息。"""
        logger.info(f"清除 {self.get_platform_name()} 的额外信息: {self._extras}")
        self._extras.clear()

    def start_agent_claim_binding(
        self, identity: RunIdentitySnapshot
    ) -> tuple[str, int]:
        """Start a new event-local Run generation for ClaimContext transport.

        Args:
            identity: Immutable identity of the newly active Run.

        Returns:
            The fixed binding ID and generation sequence for this Run.
        """

        self._agent_claim_sequence += 1
        self._agent_claim_binding_id = identity.event_binding_id
        self._agent_claim_identity = identity
        self._extras.pop(CLAIM_CONTEXT_TRANSPORT_KEY, None)
        return self._agent_claim_binding_id, self._agent_claim_sequence

    def publish_agent_claim_context(self, context: ClaimContext) -> None:
        """Publish a validated immutable context on the fixed transport key.

        Args:
            context: Completion context for the active event-local binding.

        Raises:
            ValueError: If the context is stale or belongs to another Run/event.
        """

        status = validate_claim_context(
            context,
            identity=self._agent_claim_identity,
            event_binding_id=self._agent_claim_binding_id,
            created_sequence=self._agent_claim_sequence,
        )
        active_trace_id = str(self._extras.get("agent_trace_id", "") or "").strip()
        if active_trace_id and active_trace_id != context.identity.trace_id:
            status = ObserverStatus.IDENTITY_MISMATCH
        if status is not ObserverStatus.MATCHED:
            raise ValueError(f"claim context rejected: {status.value}")
        self._extras[CLAIM_CONTEXT_TRANSPORT_KEY] = context

    def observe_agent_delivery(
        self,
        surface: DeliverySurface,
        payload: Any,
        *,
        claim_type: ClaimType = ClaimType.UNKNOWN_HIGH_RISK_CLAIM,
        claim_types: tuple[ClaimType, ...] | None = None,
        inherit_context: bool = True,
        segment_index: int | None = None,
        segment_count: int | None = None,
    ) -> DeliveryCandidate:
        """Append a privacy-safe event-local shadow delivery record.

        Args:
            surface: Structured producer delivery surface.
            payload: Payload used transiently to compute a stable digest.
            claim_type: Compatibility form of one producer claim category.
            claim_types: Structured producer claim categories.
            inherit_context: Whether the active foreground Run context applies.
            segment_index: Zero-based segment index, when segmented.
            segment_count: Total segment count, when segmented.

        Returns:
            The immutable appended observer record.
        """

        context = (
            self._extras.get(CLAIM_CONTEXT_TRANSPORT_KEY) if inherit_context else None
        )
        if not isinstance(context, ClaimContext):
            context = None
        status = validate_claim_context(
            context,
            identity=self._agent_claim_identity,
            event_binding_id=self._agent_claim_binding_id,
            created_sequence=self._agent_claim_sequence,
        )
        active_trace_id = str(self._extras.get("agent_trace_id", "") or "").strip()
        if (
            active_trace_id
            and self._agent_claim_identity is not None
            and active_trace_id != self._agent_claim_identity.trace_id
        ):
            status = ObserverStatus.IDENTITY_MISMATCH
        candidate_id = f"candidate-{uuid.uuid4().hex}"
        existing_ids = {
            record.candidate_id for record in self._agent_delivery_candidates
        }
        while candidate_id in existing_ids:
            candidate_id = f"candidate-{uuid.uuid4().hex}"
        candidate_identity = self._agent_claim_identity or RunIdentitySnapshot(
            trace_id="unbound-trace",
            run_id="unbound-run",
            runtime_instance_id="unbound-runtime",
            event_binding_id="unbound-event",
        )
        candidate = DeliveryCandidate(
            candidate_id=candidate_id,
            event_binding_id=self._agent_claim_binding_id or "unbound-event",
            identity=candidate_identity,
            surface=surface,
            claim_types=claim_types or (claim_type,),
            payload_digest=payload_digest(payload),
            segment_index=segment_index,
            segment_count=segment_count,
            created_sequence=self._agent_claim_sequence,
            identity_complete=self._agent_claim_identity is not None,
            identity_matches=status is ObserverStatus.MATCHED,
            completion_published=context is not None,
            completion_phase="post_completion" if context else "pre_completion",
            observer_status=status,
        )
        validated_status = status
        if status is ObserverStatus.MATCHED:
            validated_status = validate_delivery_candidate(
                candidate,
                context,
                identity=self._agent_claim_identity,
                event_binding_id=self._agent_claim_binding_id,
                created_sequence=self._agent_claim_sequence,
            )
        if validated_status is not status:
            candidate = DeliveryCandidate(
                candidate_id=candidate.candidate_id,
                event_binding_id=candidate.event_binding_id,
                identity=candidate.identity,
                surface=candidate.surface,
                claim_types=candidate.claim_types,
                payload_digest=candidate.payload_digest,
                segment_index=candidate.segment_index,
                segment_count=candidate.segment_count,
                created_sequence=candidate.created_sequence,
                identity_complete=candidate.identity_complete,
                identity_matches=validated_status is ObserverStatus.MATCHED,
                completion_published=candidate.completion_published,
                completion_phase=candidate.completion_phase,
                observer_status=validated_status,
            )
        self._agent_delivery_candidates.append(candidate)
        return candidate

    @contextmanager
    def agent_delivery_scope(
        self,
        surface: DeliverySurface,
        *,
        claim_types: tuple[ClaimType, ...] = (ClaimType.UNKNOWN_HIGH_RISK_CLAIM,),
        inherit_context: bool = True,
        segment_index: int | None = None,
        segment_count: int | None = None,
    ):
        """Bind one producer classification to the current async call context.

        Args:
            surface: Structured surface for the next real send in this scope.
            claim_types: Immutable producer claim categories.
            inherit_context: Whether the foreground ClaimContext applies.
            segment_index: Zero-based segment index, when segmented.
            segment_count: Total segment count, when segmented.

        Yields:
            None while the task-local classification is active.
        """

        token = _AGENT_DELIVERY_SCOPE.set(
            (
                id(self),
                surface,
                tuple(claim_types),
                inherit_context,
                segment_index,
                segment_count,
            )
        )
        bundle_id = str(self.get_extra("agent_response_bundle_id", "") or "")
        bundle_claimed = self.get_extra("agent_response_bundle_claimed", False) is True
        audit_token = _AGENT_OUTBOUND_AUDIT_SCOPE.set(
            (
                hashlib.sha256(self.event_correlation_id.encode("utf-8")).hexdigest()[
                    :16
                ]
                if self.event_correlation_id
                else "",
                hashlib.sha256(bundle_id.encode("utf-8")).hexdigest()[:16]
                if bundle_id and bundle_claimed
                else "",
            )
        )
        try:
            yield
        finally:
            _AGENT_OUTBOUND_AUDIT_SCOPE.reset(audit_token)
            _AGENT_DELIVERY_SCOPE.reset(token)

    @contextmanager
    def agent_live_tts_stream_scope(self, stream: object):
        """Bind one Live TTS stream to the current task and event.

        Args:
            stream: Exact async stream produced by the Live TTS path.

        Yields:
            None while the task-local stream binding is active.
        """

        token = _AGENT_LIVE_TTS_STREAM_SCOPE.set((id(self), stream))
        try:
            yield
        finally:
            _AGENT_LIVE_TTS_STREAM_SCOPE.reset(token)

    def consume_agent_live_tts_stream(self, stream: object) -> bool:
        """Consume a matching task-local Live TTS stream binding once.

        Args:
            stream: Current streaming result presented to RespondStage.

        Returns:
            Whether the current task holds a binding for this event and stream.
        """

        binding = _AGENT_LIVE_TTS_STREAM_SCOPE.get()
        if binding is None or binding[0] != id(self) or binding[1] is not stream:
            return False
        _AGENT_LIVE_TTS_STREAM_SCOPE.set(None)
        return True

    def get_agent_delivery_observations(self) -> tuple[DeliveryCandidate, ...]:
        """Return an immutable snapshot of event-local delivery observations.

        Returns:
            All append-only observer records currently stored on this event.
        """

        return tuple(self._agent_delivery_candidates)

    def build_terminal_delivery_request(
        self,
        message: MessageChain,
        *,
        claim_types: tuple[ClaimType, ...] = (ClaimType.UNKNOWN_HIGH_RISK_CLAIM,),
    ) -> TerminalDeliveryRequest | None:
        """Build one non-appending pre-send terminal delivery request.

        Args:
            message: Non-stream terminal message chain to classify transiently.
            claim_types: Producer claim categories for ClaimGuard validation.

        Returns:
            A request for the SHADOW boundary, or ``None`` without an active
            matching Agent ClaimContext.
        """

        context = self._extras.get(CLAIM_CONTEXT_TRANSPORT_KEY)
        if not isinstance(context, ClaimContext):
            return None
        status = validate_claim_context(
            context,
            identity=self._agent_claim_identity,
            event_binding_id=self._agent_claim_binding_id,
            created_sequence=self._agent_claim_sequence,
        )
        if status is not ObserverStatus.MATCHED or self._agent_claim_identity is None:
            return None
        candidate = DeliveryCandidate(
            candidate_id=f"pre-send-{uuid.uuid4().hex}",
            event_binding_id=self._agent_claim_binding_id,
            identity=self._agent_claim_identity,
            surface=DeliverySurface.TERMINAL_RESPONSE,
            claim_types=tuple(claim_types),
            payload_digest=payload_digest(message),
            segment_index=None,
            segment_count=None,
            created_sequence=self._agent_claim_sequence,
            identity_complete=True,
            identity_matches=True,
            completion_published=True,
            completion_phase="post_completion",
            observer_status=ObserverStatus.MATCHED,
        )
        unsupported_types = {
            ComponentType.Image,
            ComponentType.Record,
            ComponentType.Video,
            ComponentType.File,
            ComponentType.Unknown,
        }
        components = tuple(
            TerminalDeliveryComponent(
                component.type.value,
                component_content_digest(component.toDict()),
            )
            for component in message.chain
        )
        target_source = f"{self.get_platform_id()}:{self.message_obj.session_id}"
        input_source = str(getattr(self.message_obj, "message_id", "") or "input")
        return TerminalDeliveryRequest(
            candidate=candidate,
            context=context,
            input_id=hashlib.sha256(input_source.encode("utf-8")).hexdigest(),
            target=hashlib.sha256(target_source.encode("utf-8")).hexdigest(),
            components=components,
            unsupported=any(
                component.type in unsupported_types for component in message.chain
            ),
        )

    def get_terminal_delivery_ledger(self) -> TerminalDeliveryLedger:
        """Return the event-local, Run-local SHADOW delivery ledger.

        Returns:
            The mutable ledger that is discarded with this message event.
        """

        return self._agent_terminal_delivery_ledger

    def build_stream_chunk_delivery_request(
        self,
        message: MessageChain,
        sequence: int,
        *,
        claim_types: tuple[ClaimType, ...] = (ClaimType.SAFE_NON_EXECUTIONAL,),
    ) -> StreamChunkRequest | None:
        """Build one non-appending, SHADOW-only stream chunk request.

        The helper only hashes component descriptors. It never resolves media,
        touches an adapter, or reads a URI/path represented by a component.

        Args:
            message: Current stream chunk supplied by the controller.
            sequence: Monotonic zero-based chunk position.
            claim_types: Frozen producer claims for ClaimGuard evaluation.

        Returns:
            A request bound to the active ClaimContext, or ``None`` when no
            matching Agent Run owns this event.
        """

        context = self._extras.get(CLAIM_CONTEXT_TRANSPORT_KEY)
        if not isinstance(context, ClaimContext) or self._agent_claim_identity is None:
            return None
        status = validate_claim_context(
            context,
            identity=self._agent_claim_identity,
            event_binding_id=self._agent_claim_binding_id,
            created_sequence=self._agent_claim_sequence,
        )
        if status is not ObserverStatus.MATCHED:
            return None
        if not self._agent_stream_id:
            seed = ":".join(
                (
                    self._agent_claim_identity.runtime_instance_id,
                    self._agent_claim_identity.run_id,
                    self._agent_claim_identity.trace_id,
                    self._agent_claim_binding_id,
                )
            )
            self._agent_stream_id = hashlib.sha256(seed.encode("utf-8")).hexdigest()
        candidate = DeliveryCandidate(
            candidate_id=f"stream-pre-send-{uuid.uuid4().hex}",
            event_binding_id=self._agent_claim_binding_id,
            identity=self._agent_claim_identity,
            surface=DeliverySurface.STREAMING_DELTA,
            claim_types=tuple(claim_types),
            payload_digest=payload_digest(message),
            segment_index=sequence,
            segment_count=None,
            created_sequence=self._agent_claim_sequence,
            identity_complete=True,
            identity_matches=True,
            completion_published=True,
            completion_phase="post_completion",
            observer_status=ObserverStatus.MATCHED,
        )
        unsupported_types = {
            ComponentType.Record,
            ComponentType.Video,
            ComponentType.File,
            ComponentType.Unknown,
        }
        components: list[TerminalDeliveryComponent] = []
        image_without_stable_identity = False
        for component in message.chain:
            if isinstance(component, Image):
                # Gate 3B3 must not read a URL, path, or media bytes merely to
                # make a stream hash.  No stable redacted image identity is
                # currently supplied by the message component contract, so
                # keep the chunk explicit and out of delivery scope.
                components.append(
                    TerminalDeliveryComponent(
                        component.type.value,
                        component_content_digest("unverified-image-reference"),
                    )
                )
                image_without_stable_identity = True
                continue
            components.append(
                TerminalDeliveryComponent(
                    component.type.value,
                    component_content_digest(component.toDict()),
                )
            )
        target_source = f"{self.get_platform_id()}:{self.message_obj.session_id}"
        input_source = str(getattr(self.message_obj, "message_id", "") or "input")
        identity = StreamIdentity(
            runtime_instance_id=self._agent_claim_identity.runtime_instance_id,
            run_id=self._agent_claim_identity.run_id,
            trace_id=self._agent_claim_identity.trace_id,
            input_id=hashlib.sha256(input_source.encode("utf-8")).hexdigest(),
            target=hashlib.sha256(target_source.encode("utf-8")).hexdigest(),
            stream_id=self._agent_stream_id,
        )
        return StreamChunkRequest(
            identity=identity,
            context=context,
            candidate=candidate,
            sequence=sequence,
            components=tuple(components),
            unsupported=any(
                component.type in unsupported_types for component in message.chain
            )
            or image_without_stable_identity,
        )

    def get_stream_delivery_ledger(self) -> StreamDeliveryLedger:
        """Return the event-local, Run-local Gate 3B3 stream ledger."""

        return self._agent_stream_delivery_ledger

    def track_temporary_local_file(self, path: str) -> None:
        if path and path not in self._temporary_local_files:
            self._temporary_local_files.append(path)

    def cleanup_temporary_local_files(self) -> None:
        paths = list(self._temporary_local_files)
        self._temporary_local_files.clear()
        for path in paths:
            try:
                if os.path.exists(path):
                    os.remove(path)
            except OSError as e:
                logger.warning(
                    "Failed to remove temporary local file %s: %s",
                    path,
                    e,
                )

    def is_private_chat(self) -> bool:
        """是否是私聊。"""
        return self.get_message_type() == MessageType.FRIEND_MESSAGE

    def is_wake_up(self) -> bool:
        """是否是唤醒机器人的事件。"""
        return self.is_wake

    def is_admin(self) -> bool:
        """是否是管理员。"""
        return self.role == "admin"

    async def process_buffer(self, buffer: str, pattern: re.Pattern) -> str:
        """将消息缓冲区中的文本按指定正则表达式分割后发送至消息平台，作为不支持流式输出平台的Fallback。"""
        while True:
            match = re.search(pattern, buffer)
            if not match:
                break
            matched_text = match.group()
            await self.send(MessageChain([Plain(matched_text)]))
            buffer = buffer[match.end() :]
            await asyncio.sleep(1.5)  # 限速
        return buffer

    async def send_streaming(
        self,
        generator: AsyncGenerator[MessageChain, None],
        use_fallback: bool = False,
    ) -> None:
        """发送流式消息到消息平台，使用异步生成器。
        目前仅支持: telegram，qq official 私聊。
        Fallback仅支持 aiocqhttp。
        """
        try:
            classification = _AGENT_DELIVERY_SCOPE.get()
            if classification is not None and classification[0] == id(self):
                (
                    _,
                    surface,
                    claim_types,
                    inherit_context,
                    segment_index,
                    segment_count,
                ) = classification
                _AGENT_DELIVERY_SCOPE.set(None)
            else:
                surface = DeliverySurface.UNCLASSIFIED_AGENT_DELIVERY
                claim_types = (ClaimType.UNKNOWN_HIGH_RISK_CLAIM,)
                inherit_context = True
                segment_index = None
                segment_count = None
            self.observe_agent_delivery(
                surface,
                "streaming-generator",
                claim_types=claim_types,
                inherit_context=inherit_context,
                segment_index=segment_index,
                segment_count=segment_count,
            )
        except Exception:
            logger.warning(
                "Shadow delivery observer failed before streaming.", exc_info=True
            )
        asyncio.create_task(
            Metric.upload(msg_event_tick=1, adapter_name=self.platform_meta.name),
        )
        self._has_send_oper = True
        self._send_oper_count += 1

    async def send_typing(self) -> None:
        """发送输入中状态。

        默认实现为空，由具体平台按需重写。
        """

    async def stop_typing(self) -> None:
        """停止输入中状态。

        默认实现为空，由具体平台按需重写。
        """

    async def _pre_send(self) -> None:
        """调度器会在执行 send() 前调用该方法 deprecated in v3.5.18"""

    async def _post_send(self) -> None:
        """调度器会在执行 send() 后调用该方法 deprecated in v3.5.18"""

    def set_result(self, result: MessageEventResult | str) -> None:
        """设置消息事件的结果。

        Note:
            事件处理器可以通过设置结果来控制事件是否继续传播，并向消息适配器发送消息。

            如果没有设置 `MessageEventResult` 中的 result_type，默认为 CONTINUE。即事件将会继续向后面的 listener 或者 command 传播。

        Example:
        ```
        async def ban_handler(self, event: AstrMessageEvent):
            if event.get_sender_id() in self.blacklist:
                event.set_result(MessageEventResult().set_console_log("由于用户在黑名单，因此消息事件中断处理。")).set_result_type(EventResultType.STOP)
                return

        async def check_count(self, event: AstrMessageEvent):
            self.count += 1
            event.set_result(MessageEventResult().set_console_log("数量已增加", logging.DEBUG).set_result_type(EventResultType.CONTINUE))
            return
        ```

        """
        if isinstance(result, str):
            result = MessageEventResult().message(result)
        # 兼容外部插件或调用方传入的 chain=None 的情况，确保为可迭代列表
        if isinstance(result, MessageEventResult) and result.chain is None:
            result.chain = []
        self._result = result

    def stop_event(self) -> None:
        """终止事件传播。"""
        self._force_stopped = True
        if self._result is None:
            self.set_result(MessageEventResult().stop_event())
        else:
            self._result.stop_event()

    def continue_event(self) -> None:
        """继续事件传播。"""
        self._force_stopped = False
        if self._result is None:
            self.set_result(MessageEventResult().continue_event())
        else:
            self._result.continue_event()

    def is_stopped(self) -> bool:
        """是否终止事件传播。"""
        if self._force_stopped:
            return True
        if self._result is None:
            return False  # 默认是继续传播
        return self._result.is_stopped()

    def should_call_llm(self, call_llm: bool) -> None:
        """是否在此消息事件中禁止默认的 LLM 请求。

        只会阻止 AstrBot 默认的 LLM 请求链路，不会阻止插件中的 LLM 请求。
        """
        self.call_llm = call_llm

    def get_result(self) -> MessageEventResult | None:
        """获取消息事件的结果。"""
        return self._result

    def clear_result(self) -> None:
        """清除消息事件的结果。"""
        self._result = None

    """消息链相关"""

    def make_result(self) -> MessageEventResult:
        """创建一个空的消息事件结果。

        Example:
        ```python
        # 纯文本回复
        yield event.make_result().message("Hi")
        # 发送图片
        yield event.make_result().url_image("https://example.com/image.jpg")
        yield event.make_result().file_image("image.jpg")
        ```

        """
        return MessageEventResult()

    def plain_result(self, text: str) -> MessageEventResult:
        """创建一个空的消息事件结果，只包含一条文本消息。"""
        return MessageEventResult().message(text)

    def image_result(self, url_or_path: str) -> MessageEventResult:
        """创建一个空的消息事件结果，只包含一条图片消息。

        根据开头是否包含 http 来判断是网络图片还是本地图片。
        """
        if url_or_path.startswith("http"):
            return MessageEventResult().url_image(url_or_path)
        return MessageEventResult().file_image(url_or_path)

    def chain_result(self, chain: list[BaseMessageComponent]) -> MessageEventResult:
        """创建一个空的消息事件结果，包含指定的消息链。"""
        mer = MessageEventResult()
        mer.chain = chain
        return mer

    """LLM 请求相关"""

    def request_llm(
        self,
        prompt: str,
        func_tool_manager=None,
        tool_set: ToolSet | None = None,
        session_id: str = "",
        image_urls: list[str] | None = None,
        audio_urls: list[str] | None = None,
        contexts: list | None = None,
        system_prompt: str = "",
        conversation: Conversation | None = None,
    ) -> ProviderRequest:
        """创建一个 LLM 请求。

        Examples:
        ```py
        yield event.request_llm(prompt="hi")
        ```
        prompt: 提示词

        system_prompt: 系统提示词

        session_id: 已经过时，留空即可

        image_urls: 可以是 base64:// 或者 http:// 开头的图片链接，也可以是本地图片路径。

        audio_urls: 音频 URL 列表，也支持本地路径。

        contexts: 当指定 contexts 时，将会使用 contexts 作为上下文。如果同时传入了 conversation，将会忽略 conversation。

        func_tool_manager: [Deprecated] 函数工具管理器，用于调用函数工具。用 self.context.get_llm_tool_manager() 获取。已过时，请使用 tool_set 参数代替。

        conversation: 可选。如果指定，将在指定的对话中进行 LLM 请求。对话的人格会被用于 LLM 请求，并且结果将会被记录到对话中。

        """
        if image_urls is None:
            image_urls = []
        if audio_urls is None:
            audio_urls = []
        if contexts is None:
            contexts = []
        if len(contexts) > 0 and conversation:
            conversation = None

        return ProviderRequest(
            prompt=prompt,
            session_id=session_id,
            image_urls=image_urls,
            audio_urls=audio_urls,
            # func_tool=func_tool_manager,
            func_tool=tool_set,
            contexts=contexts,
            system_prompt=system_prompt,
            conversation=conversation,
        )

    """平台适配器"""

    async def send(self, message: MessageChain) -> None:
        """发送消息到消息平台。

        Args:
            message (MessageChain): 消息链，具体使用方式请参考文档。

        """
        # Leverage BLAKE2 hash function to generate a non-reversible hash of the sender ID for privacy.
        hash_obj = hashlib.blake2b(self.get_sender_id().encode("utf-8"), digest_size=16)
        sid = str(uuid.UUID(bytes=hash_obj.digest()))
        try:
            classification = _AGENT_DELIVERY_SCOPE.get()
            if classification is not None and classification[0] == id(self):
                (
                    _,
                    surface,
                    claim_types,
                    inherit_context,
                    segment_index,
                    segment_count,
                ) = classification
                _AGENT_DELIVERY_SCOPE.set(None)
            else:
                surface = DeliverySurface.UNCLASSIFIED_AGENT_DELIVERY
                claim_types = (ClaimType.UNKNOWN_HIGH_RISK_CLAIM,)
                inherit_context = True
                segment_index = None
                segment_count = None
            self.observe_agent_delivery(
                surface,
                message,
                claim_types=claim_types,
                inherit_context=inherit_context,
                segment_index=segment_index,
                segment_count=segment_count,
            )
        except Exception:
            logger.warning(
                "Shadow delivery observer failed before send.", exc_info=True
            )
        asyncio.create_task(
            Metric.upload(
                msg_event_tick=1,
                adapter_name=self.platform_meta.name,
                sid=sid,
            ),
        )
        self._has_send_oper = True
        self._send_oper_count += 1

    async def react(self, emoji: str) -> None:
        """对消息添加表情回应。

        默认实现为发送一条包含该表情的消息。
        注意：此实现并不一定符合所有平台的原生“表情回应”行为。
        如需支持平台原生的消息反应功能，请在对应平台的子类中重写本方法。
        """
        await self.send(MessageChain([Plain(emoji)]))

    async def get_group(self, group_id: str | None = None, **kwargs) -> Group | None:
        """获取一个群聊的数据, 如果不填写 group_id: 如果是私聊消息，返回 None。如果是群聊消息，返回当前群聊的数据。

        适配情况:

        - aiocqhttp(OneBotv11)
        """
