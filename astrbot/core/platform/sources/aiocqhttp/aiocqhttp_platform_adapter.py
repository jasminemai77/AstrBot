import asyncio
import hashlib
import inspect
import itertools
import json
import logging
import os
import secrets
import time
import uuid
from collections.abc import Awaitable
from typing import Any, cast

from aiocqhttp import CQHttp, Event
from aiocqhttp.api_impl import ApiNotAvailable, WebSocketReverseApi
from aiocqhttp.exceptions import ActionFailed

from astrbot.api import logger
from astrbot.api.event import MessageChain
from astrbot.api.message_components import *
from astrbot.api.platform import (
    AstrBotMessage,
    MessageMember,
    MessageType,
    Platform,
    PlatformMetadata,
)
from astrbot.core.operations.gate_b_lite_one_shot import (
    GATE_B_FIXED_REPLY,
    GateBLiteOneShotAuthority,
    gate_b_lite_enabled,
)
from astrbot.core.operations.global_outbound_deny import (
    GlobalOutboundDenyPolicy,
    OneBotActionCategory,
    UnboundUserVisibleOutboundError,
)
from astrbot.core.platform.astr_message_event import (
    MessageSesion,
    get_agent_outbound_audit_hashes,
    is_system_notification_outbound,
    system_notification_outbound_scope,
)

from ...register import register_platform_adapter
from .aiocqhttp_internal_sender import AiocqhttpInternalReplySender
from .aiocqhttp_message_event import *
from .aiocqhttp_message_event import AiocqhttpMessageEvent


def _validate_onebot_response(result):
    """Validate the minimal OneBot response envelope before success accounting."""
    if not isinstance(result, dict):
        raise RuntimeError("Malformed OneBot response")
    status = result.get("status")
    retcode = result.get("retcode")
    if status not in {"ok", "failed"} or not isinstance(retcode, int):
        raise RuntimeError("Malformed OneBot response")
    if status == "ok" and retcode != 0:
        raise RuntimeError("Malformed OneBot response")
    if status == "failed" and retcode == 0:
        raise RuntimeError("Malformed OneBot response")
    return result


def _reject_unbound_user_visible_action(
    category: OneBotActionCategory,
    event_hash: str,
    bundle_hash: str,
) -> None:
    """Fail closed before a user-event action can bypass response-bundle binding.

    Args:
        category: Final OneBot action classification.
        event_hash: Task-local event audit hash, if the sender bound one.
        bundle_hash: Task-local claimed response-bundle hash, if present.

    Raises:
        UnboundUserVisibleOutboundError: If a visible action lacks a user-event
            response-bundle binding and is not an explicit system notification.
    """

    if (
        category is OneBotActionCategory.USER_VISIBLE
        and not is_system_notification_outbound()
        and not (event_hash and bundle_hash)
    ):
        logger.warning(
            "auxiliary_send_blocked=true network_call_performed=false "
            "system_notification=false"
        )
        raise UnboundUserVisibleOutboundError()


class _GuardedReverseWebsocket:
    """Expose only policy-checked outbound writes for a reverse OneBot socket."""

    __slots__ = ("_close", "_hash", "_matches", "_send")

    def __init__(self, websocket, policy: GlobalOutboundDenyPolicy) -> None:
        raw_send = websocket.send
        raw_close = websocket.close

        async def guarded_send(payload) -> None:
            action = ""
            frame = None
            if isinstance(payload, str):
                try:
                    frame = json.loads(payload)
                except (TypeError, ValueError):
                    frame = None
                if isinstance(frame, dict) and isinstance(frame.get("action"), str):
                    action = frame["action"]
            category = policy.classify(action)
            event_hash, bundle_hash = get_agent_outbound_audit_hashes()
            category = policy.authorize(
                action,
                params=frame.get("params") if isinstance(frame, dict) else {},
            )
            _reject_unbound_user_visible_action(category, event_hash, bundle_hash)
            policy.record_network_send_call(category)
            is_platform_send = category is OneBotActionCategory.USER_VISIBLE
            if is_platform_send:
                logger.info(
                    "platform_send_attempted=true platform_send_succeeded=false "
                    "network_call_performed=true platform_message_id_present=false "
                    "platform_message_id_hash=NONE response_bundle_id_hash=%s "
                    "event_id_hash=%s send_failure_type=NONE",
                    bundle_hash or "NONE",
                    event_hash or "NONE",
                )
            try:
                await raw_send(payload)
            except BaseException as exc:
                policy.complete_one_shot_action(False)
                if is_platform_send:
                    logger.info(
                        "platform_send_attempted=true platform_send_succeeded=false "
                        "network_call_performed=true platform_message_id_present=false "
                        "platform_message_id_hash=NONE response_bundle_id_hash=%s "
                        "event_id_hash=%s send_failure_type=%s",
                        bundle_hash or "NONE",
                        event_hash or "NONE",
                        type(exc).__name__,
                    )
                raise
            policy.complete_one_shot_action(True)
            if is_platform_send:
                logger.info(
                    "platform_send_attempted=true platform_send_succeeded=true "
                    "network_call_performed=true platform_message_id_present=false "
                    "platform_message_id_hash=NONE response_bundle_id_hash=%s "
                    "event_id_hash=%s send_failure_type=NONE",
                    bundle_hash or "NONE",
                    event_hash or "NONE",
                )

        async def guarded_close(*args, **kwargs) -> None:
            await raw_close(*args, **kwargs)

        object.__setattr__(self, "_send", guarded_send)
        object.__setattr__(self, "_close", guarded_close)
        object.__setattr__(self, "_hash", hash(websocket))
        object.__setattr__(self, "_matches", lambda other: websocket == other)

    def __getattribute__(self, name: str):
        """Expose only the controlled transport operations and identity hooks."""
        if name in {"send", "close"}:
            return object.__getattribute__(self, f"_{name}")
        if name.startswith("_"):
            raise AttributeError("raw reverse WebSocket access is not available")
        return object.__getattribute__(self, name)

    def __hash__(self) -> int:
        """Preserve the wrapped socket's identity for reverse-event membership."""
        return object.__getattribute__(self, "_hash")

    def __eq__(self, other) -> bool:
        """Match the raw current socket during the library's cleanup callbacks."""
        return object.__getattribute__(self, "_matches")(other)


class _GuardedReverseWebsocketClients(dict):
    """Wrap every reverse API socket before library or plugin code can retrieve it."""

    def __init__(self, policy: GlobalOutboundDenyPolicy, raw_store=None) -> None:
        super().__init__()
        self._policy = policy
        self._raw_store = raw_store

    def __setitem__(self, key, value) -> None:
        """Store a write-guarded socket while preserving normal mapping behavior."""
        if self._raw_store is not None:
            self._raw_store[key] = value
        if not isinstance(value, _GuardedReverseWebsocket):
            value = _GuardedReverseWebsocket(value, self._policy)
        super().__setitem__(key, value)

    def __delitem__(self, key) -> None:
        """Remove a socket from both controlled and raw client stores."""
        super().__delitem__(key)
        if self._raw_store is not None:
            self._raw_store.pop(key, None)

    def clear(self) -> None:
        """Clear controlled and raw socket stores together."""
        super().clear()
        if self._raw_store is not None:
            self._raw_store.clear()


class _GuardedReverseWebsocketClientsSet(set):
    """Wrap universal reverse-event sockets without exposing raw write capability."""

    def __init__(self, policy: GlobalOutboundDenyPolicy, raw_store=None) -> None:
        super().__init__()
        self._policy = policy
        self._raw_store = raw_store

    def add(self, element) -> None:
        """Store a write-guarded socket while preserving membership semantics."""
        if self._raw_store is not None:
            self._raw_store.add(element)
        if not isinstance(element, _GuardedReverseWebsocket):
            element = _GuardedReverseWebsocket(element, self._policy)
        super().add(element)

    def discard(self, element) -> None:
        """Remove a socket from both controlled and raw membership sets."""
        super().discard(element)
        if self._raw_store is not None:
            self._raw_store.discard(element)

    def remove(self, element) -> None:
        """Remove a socket and raise when it is not present."""
        super().remove(element)
        if self._raw_store is not None:
            self._raw_store.remove(element)

    def clear(self) -> None:
        """Clear controlled and raw socket membership sets together."""
        super().clear()
        if self._raw_store is not None:
            self._raw_store.clear()


class RawOneBotTransport:
    """Adapter-private terminal OneBot transport without policy checks."""

    def __init__(self, call_action) -> None:
        self._call_action = call_action

    async def call_action(self, action: str, **params):
        """Invoke the captured HTTP or reverse-WebSocket callable directly."""
        return await self._call_action(action, **params)


class ControlledOneBotTransport:
    """Adapter-private public transport that always applies the outbound guard."""

    def __init__(self, adapter: "AiocqhttpAdapter", raw_transport: RawOneBotTransport):
        self._adapter = adapter
        self._raw_transport = raw_transport

    async def call_action(self, action: str, **params):
        """Authorize an action before forwarding it to the raw transport."""
        return await self._adapter._guarded_onebot_transport_call_action(
            self._raw_transport.call_action, action, **params
        )


@register_platform_adapter(
    "aiocqhttp",
    "适用于 OneBot V11 标准的消息平台适配器，支持反向 WebSockets。",
    support_streaming_message=False,
)
class AiocqhttpAdapter(Platform):
    def __init__(
        self,
        platform_config: dict,
        platform_settings: dict,
        event_queue: asyncio.Queue,
    ) -> None:
        super().__init__(platform_config, event_queue)

        self.settings = platform_settings
        self.host = platform_config["ws_reverse_host"]
        self.port = platform_config["ws_reverse_port"]

        self.metadata = PlatformMetadata(
            name="aiocqhttp",
            description="适用于 OneBot 标准的消息平台适配器，支持反向 WebSockets。",
            id=cast(str, self.config.get("id")),
            support_streaming_message=False,
        )

        self._bot = CQHttp(
            use_ws_reverse=True,
            import_name="aiocqhttp",
            api_timeout_sec=180,
            access_token=platform_config.get(
                "ws_reverse_token",
            ),  # 以防旧版本配置不存在
        )

        self.gate_b_lite_authority = (
            GateBLiteOneShotAuthority(secrets.token_urlsafe(32))
            if gate_b_lite_enabled()
            else None
        )
        self.global_outbound_deny_policy = GlobalOutboundDenyPolicy(
            self.gate_b_lite_authority
        )
        raw_api_clients = {}
        raw_event_clients = set()
        guarded_api_clients = _GuardedReverseWebsocketClients(
            self.global_outbound_deny_policy, raw_api_clients
        )
        guarded_event_clients = _GuardedReverseWebsocketClientsSet(
            self.global_outbound_deny_policy, raw_event_clients
        )
        self._bot._wsr_api_clients = guarded_api_clients
        self._bot._wsr_event_clients = guarded_event_clients
        self._bot._api._wsr_api._api_clients = guarded_api_clients
        self._bot._api._wsr_api._event_clients = guarded_event_clients
        raw_wsr_api = WebSocketReverseApi(
            raw_api_clients,
            raw_event_clients,
            self._bot._api._wsr_api._timeout_sec,
        )
        raw_wsr_call_action = raw_wsr_api.call_action
        raw_http_call_action = self._bot._api._http_api.call_action

        async def raw_call_action(action: str, **params):
            try:
                return await raw_wsr_call_action(action, **params)
            except ApiNotAvailable:
                return await raw_http_call_action(action, **params)

        self._raw_transport = RawOneBotTransport(raw_call_action)
        self._raw_onebot_api_call_action = self._raw_transport.call_action

        async def guarded_wsr_call_action(action: str, **params):
            return await self._guarded_onebot_transport_call_action(
                raw_wsr_call_action, action, **params
            )

        async def guarded_http_call_action(action: str, **params):
            return await self._guarded_onebot_transport_call_action(
                raw_http_call_action, action, **params
            )

        self._controlled_transport = ControlledOneBotTransport(self, self._raw_transport)
        self._bot._api._wsr_api.call_action = guarded_wsr_call_action
        self._bot._api._http_api.call_action = guarded_http_call_action
        self.bot = self._bot
        self._pipeline_reply_sender = AiocqhttpInternalReplySender(
            self._bot, self._raw_onebot_api_call_action
        )

        self.platform_only_inbound_transport_event_count = 0
        self.platform_only_inbound_event_type_observed = False
        self.platform_only_inbound_received_by_current_run = False
        self.platform_only_inbound_timestamp_present = False

        @self._bot.on_request()
        async def request(event: Event) -> None:
            await self._handle_transport_event(
                event, record_inbound=False, failure_label="request"
            )

        @self._bot.on_notice()
        async def notice(event: Event) -> None:
            await self._handle_transport_event(
                event, record_inbound=False, failure_label="notice"
            )

        @self._bot.on_message("group")
        async def group(event: Event) -> None:
            await self._handle_transport_event(
                event, record_inbound=True, failure_label="group"
            )

        @self._bot.on_message("private")
        async def private(event: Event) -> None:
            await self._handle_transport_event(
                event, record_inbound=True, failure_label="private"
            )

        @self._bot.on_websocket_connection
        def on_websocket_connection(_) -> None:
            logger.info("aiocqhttp(OneBot v11) 适配器已连接。")

    async def _guarded_onebot_api_call_action(self, action: str, **params):
        """Apply the final global policy before any OneBot action reaches the client.

        Args:
            action: The requested OneBot action name.
            **params: Opaque action parameters passed unchanged to normal mode.

        Returns:
            The unmodified result from the underlying OneBot client.

        Raises:
            GlobalOutboundDeniedError: When global denial blocks a side effect.
        """
        category = self.global_outbound_deny_policy.classify(action)
        event_hash, bundle_hash = get_agent_outbound_audit_hashes()
        category = self.global_outbound_deny_policy.authorize(action, params=params)
        _reject_unbound_user_visible_action(category, event_hash, bundle_hash)
        self.global_outbound_deny_policy.record_network_send_call(category)
        is_platform_send = category is OneBotActionCategory.USER_VISIBLE
        if is_platform_send:
            logger.info(
                "platform_send_attempted=true platform_send_succeeded=false "
                "network_call_performed=true platform_message_id_present=false "
                "platform_message_id_hash=NONE response_bundle_id_hash=%s "
                "event_id_hash=%s send_failure_type=NONE",
                bundle_hash or "NONE",
                event_hash or "NONE",
            )
        try:
            result = await self._raw_onebot_api_call_action(action, **params)
        except BaseException as exc:
            self.global_outbound_deny_policy.complete_one_shot_action(False)
            if is_platform_send:
                logger.info(
                    "platform_send_attempted=true platform_send_succeeded=false "
                    "network_call_performed=true platform_message_id_present=false "
                    "platform_message_id_hash=NONE response_bundle_id_hash=%s "
                    "event_id_hash=%s send_failure_type=%s",
                    bundle_hash or "NONE",
                    event_hash or "NONE",
                    type(exc).__name__,
                )
            raise
        finally:
            pass
        try:
            result = _validate_onebot_response(result)
        except BaseException:
            self.global_outbound_deny_policy.complete_one_shot_action(False)
            raise
        self.global_outbound_deny_policy.complete_one_shot_action(
            not isinstance(result, dict) or result.get("status") in {None, "ok"}
        )
        data = result.get("data") if isinstance(result, dict) else None
        message_id = str(data.get("message_id") or "") if isinstance(data, dict) else ""
        succeeded = not isinstance(result, dict) or result.get("status") in {None, "ok"}
        if is_platform_send:
            logger.info(
                "platform_send_attempted=true platform_send_succeeded=%s "
                "network_call_performed=true platform_message_id_present=%s "
                "platform_message_id_hash=%s response_bundle_id_hash=%s "
                "event_id_hash=%s send_failure_type=NONE",
                succeeded,
                bool(message_id),
                hashlib.sha256(message_id.encode("utf-8")).hexdigest()[:16]
                if message_id
                else "NONE",
                bundle_hash or "NONE",
                event_hash or "NONE",
            )
        return result

    async def _guarded_onebot_transport_call_action(
        self, raw_call_action, action: str, **params
    ):
        """Apply the policy at the final Action transport unless already checked.

        Args:
            raw_call_action: The unwrapped terminal Action transport callable.
            action: The requested OneBot action name.
            **params: Opaque action parameters passed unchanged to normal mode.

        Returns:
            The result returned by the terminal transport.
        """

        category = self.global_outbound_deny_policy.classify(action)
        event_hash, bundle_hash = get_agent_outbound_audit_hashes()
        category = self.global_outbound_deny_policy.authorize(action, params=params)
        _reject_unbound_user_visible_action(category, event_hash, bundle_hash)
        self.global_outbound_deny_policy.record_network_send_call(category)
        is_platform_send = category is OneBotActionCategory.USER_VISIBLE
        if is_platform_send:
            logger.info(
                "platform_send_attempted=true platform_send_succeeded=false "
                "network_call_performed=true platform_message_id_present=false "
                "platform_message_id_hash=NONE response_bundle_id_hash=%s "
                "event_id_hash=%s send_failure_type=NONE",
                bundle_hash or "NONE",
                event_hash or "NONE",
            )
        try:
            result = await raw_call_action(action, **params)
        except BaseException as exc:
            self.global_outbound_deny_policy.complete_one_shot_action(False)
            if is_platform_send:
                logger.info(
                    "platform_send_attempted=true platform_send_succeeded=false "
                    "network_call_performed=true platform_message_id_present=false "
                    "platform_message_id_hash=NONE response_bundle_id_hash=%s "
                    "event_id_hash=%s send_failure_type=%s",
                    bundle_hash or "NONE",
                    event_hash or "NONE",
                    type(exc).__name__,
                )
            raise
        finally:
            pass
        try:
            result = _validate_onebot_response(result)
        except BaseException:
            self.global_outbound_deny_policy.complete_one_shot_action(False)
            raise
        succeeded = not isinstance(result, dict) or result.get("status") in {None, "ok"}
        self.global_outbound_deny_policy.complete_one_shot_action(succeeded)
        data = result.get("data") if isinstance(result, dict) else None
        message_id = str(data.get("message_id") or "") if isinstance(data, dict) else ""
        if is_platform_send:
            logger.info(
                "platform_send_attempted=true platform_send_succeeded=%s "
                "network_call_performed=true platform_message_id_present=%s "
                "platform_message_id_hash=%s response_bundle_id_hash=%s "
                "event_id_hash=%s send_failure_type=NONE",
                succeeded,
                bool(message_id),
                hashlib.sha256(message_id.encode("utf-8")).hexdigest()[:16]
                if message_id
                else "NONE",
                bundle_hash or "NONE",
                event_hash or "NONE",
            )
        return result

    async def _handle_transport_event(
        self, event: Event, *, record_inbound: bool, failure_label: str
    ) -> None:
        """Handle an inbound transport event without changing normal mode behavior.

        Args:
            event: The OneBot event supplied by the adapter transport.
            record_inbound: Whether this callback represents an inbound user message.
            failure_label: The legacy callback label used for normal-mode logging.
        """
        if await self._handle_gate_b_lite_one_shot(event):
            return
        if os.environ.get("ASTRBOT_BASE_RUNTIME_PLATFORM_ONLY", "").strip() == "1":
            if record_inbound:
                self.platform_only_inbound_transport_event_count += 1
                self.platform_only_inbound_event_type_observed = True
                self.platform_only_inbound_received_by_current_run = True
                self.platform_only_inbound_timestamp_present = True
                logger.info(
                    "platform_only_inbound_transport_event count=%s "
                    "event_type_present=true received_by_current_run=true "
                    "timestamp_present=true",
                    self.platform_only_inbound_transport_event_count,
                )
            return

        try:
            abm = await self.convert_message(event)
            if abm:
                await self.handle_msg(abm)
        except Exception as e:
            logger.exception(f"Handle {failure_label} message failed: {e}")

    async def _handle_gate_b_lite_one_shot(self, event: Event) -> bool:
        """Reply only once to the first qualifying event through the final policy.

        Args:
            event: The current raw aiocqhttp transport event.

        Returns:
            Whether Gate B Lite owns this event and suppresses ordinary dispatch.
        """

        authority = self.gate_b_lite_authority
        if authority is None:
            return False
        with authority.bind_first_qualifying_event(event) as owns_event:
            if not owns_event:
                return False
            try:
                with system_notification_outbound_scope():
                    if event.get("message_type") == "group":
                        await self._bot.send_group_msg(
                            group_id=int(event["group_id"]),
                            message=[
                                {"type": "text", "data": {"text": GATE_B_FIXED_REPLY}}
                            ],
                        )
                    else:
                        await self._bot.send_private_msg(
                            user_id=int(event["user_id"]),
                            message=[
                                {"type": "text", "data": {"text": GATE_B_FIXED_REPLY}}
                            ],
                        )
            except BaseException:
                logger.warning("gate_b_lite_one_shot=FAILED_NO_RETRY")
            else:
                logger.info("gate_b_lite_one_shot=COMPLETED")
            return True

    async def send_by_session(
        self,
        session: MessageSesion,
        message_chain: MessageChain,
    ) -> None:
        is_group = session.message_type == MessageType.GROUP_MESSAGE
        if is_group:
            session_id = session.session_id.split("_")[-1]
        else:
            session_id = session.session_id
        await AiocqhttpMessageEvent.send_message(
            bot=self.bot,
            message_chain=message_chain,
            event=None,  # 这里不需要 event，因为是通过 session 发送的
            is_group=is_group,
            session_id=session_id,
        )
        await super().send_by_session(session, message_chain)

    async def convert_message(self, event: Event) -> AstrBotMessage | None:
        logger.debug(f"[aiocqhttp] RawMessage {event}")

        if event["post_type"] == "message":
            abm = await self._convert_handle_message_event(event)
            if abm.sender.user_id == "2854196310":
                # 屏蔽 QQ 管家的消息
                return None
        elif event["post_type"] == "notice":
            abm = await self._convert_handle_notice_event(event)
        elif event["post_type"] == "request":
            abm = await self._convert_handle_request_event(event)

        return abm

    async def _convert_handle_request_event(self, event: Event) -> AstrBotMessage:
        """OneBot V11 请求类事件"""
        abm = AstrBotMessage()
        abm.self_id = str(event.self_id)
        abm.sender = MessageMember(
            user_id=str(event.user_id), nickname=str(event.user_id)
        )
        abm.type = MessageType.OTHER_MESSAGE
        if event.get("group_id"):
            abm.type = MessageType.GROUP_MESSAGE
            abm.group_id = str(event.group_id)
        else:
            abm.type = MessageType.FRIEND_MESSAGE
        abm.session_id = (
            str(event.group_id)
            if abm.type == MessageType.GROUP_MESSAGE
            else abm.sender.user_id
        )
        abm.message_str = ""
        abm.message = []
        abm.timestamp = int(time.time())
        abm.message_id = uuid.uuid4().hex
        abm.raw_message = event
        return abm

    async def _convert_handle_notice_event(self, event: Event) -> AstrBotMessage:
        """OneBot V11 通知类事件"""
        abm = AstrBotMessage()
        abm.self_id = str(event.self_id)
        abm.sender = MessageMember(
            user_id=str(event.user_id), nickname=str(event.user_id)
        )
        abm.type = MessageType.OTHER_MESSAGE
        if event.get("group_id"):
            abm.group_id = str(event.group_id)
            abm.type = MessageType.GROUP_MESSAGE
        else:
            abm.type = MessageType.FRIEND_MESSAGE
        abm.session_id = (
            str(event.group_id)
            if abm.type == MessageType.GROUP_MESSAGE
            else abm.sender.user_id
        )
        abm.message_str = ""
        abm.message = []
        abm.raw_message = event
        abm.timestamp = int(time.time())
        abm.message_id = uuid.uuid4().hex

        if "sub_type" in event:
            if event["sub_type"] == "poke" and "target_id" in event:
                abm.message.append(Poke(id=str(event["target_id"])))

        return abm

    async def _convert_handle_message_event(
        self,
        event: Event,
        get_reply=True,
    ) -> AstrBotMessage:
        """OneBot V11 消息类事件

        @param event: 事件对象
        @param get_reply: 是否获取回复消息。这个参数是为了防止多个回复嵌套。
        """
        assert event.sender is not None
        abm = AstrBotMessage()
        abm.self_id = str(event.self_id)
        abm.sender = MessageMember(
            str(event.sender["user_id"]),
            event.sender.get("card") or event.sender.get("nickname", "N/A"),
        )
        if event["message_type"] == "group":
            abm.type = MessageType.GROUP_MESSAGE
            abm.group_id = str(event.group_id)
            abm.group = Group(str(event.group_id))
            abm.group.group_name = event.get("group_name", "N/A")
        elif event["message_type"] == "private":
            abm.type = MessageType.FRIEND_MESSAGE
        abm.session_id = (
            str(event.group_id)
            if abm.type == MessageType.GROUP_MESSAGE
            else abm.sender.user_id
        )

        abm.message_id = str(event.message_id)
        abm.message = []

        message_str = ""
        if not isinstance(event.message, list):
            err = f"aiocqhttp: 无法识别的消息类型: {event.message!s}，此条消息将被忽略。如果您在使用 go-cqhttp，请将其配置文件中的 message.post-format 更改为 array。"
            logger.critical(err)
            try:
                await self._bot.send(event, err)
            except BaseException as e:
                logger.error(f"回复消息失败: {e}")
            raise ValueError(err)

        # 按消息段类型类型适配
        routing_params = {"self_id": event.self_id} if event.self_id else {}
        for t, m_group in itertools.groupby(event.message, key=lambda x: x["type"]):
            a = None
            if t == "text":
                current_text = "".join(m["data"]["text"] for m in m_group).strip()
                if not current_text:
                    # 如果文本段为空，则跳过
                    continue
                message_str += current_text
                a = ComponentTypes[t](text=current_text)
                abm.message.append(a)

            elif t == "file":
                for m in m_group:
                    if m["data"].get("url") and m["data"].get("url").startswith("http"):
                        # Lagrange
                        logger.info("guessing lagrange")
                        # 检查多个可能的文件名字段
                        file_name = (
                            m["data"].get("file_name", "")
                            or m["data"].get("name", "")
                            or m["data"].get("file", "")
                            or "file"
                        )
                        abm.message.append(File(name=file_name, url=m["data"]["url"]))
                    else:
                        try:
                            # Napcat
                            ret = None
                            if abm.type == MessageType.GROUP_MESSAGE:
                                ret = await self._bot.call_action(
                                    action="get_group_file_url",
                                    file_id=event.message[0]["data"]["file_id"],
                                    group_id=event.group_id,
                                    **routing_params,
                                )
                            elif abm.type == MessageType.FRIEND_MESSAGE:
                                ret = await self._bot.call_action(
                                    action="get_private_file_url",
                                    file_id=event.message[0]["data"]["file_id"],
                                    **routing_params,
                                )
                            if ret and "url" in ret:
                                file_url = ret["url"]  # https
                                # 优先从 API 返回值获取文件名，其次从原始消息数据获取
                                file_name = (
                                    ret.get("file_name", "")
                                    or ret.get("name", "")
                                    or m["data"].get("file", "")
                                    or m["data"].get("file_name", "")
                                )
                                a = File(name=file_name, url=file_url)
                                abm.message.append(a)
                            else:
                                logger.error(f"获取文件失败: {ret}")

                        except ActionFailed as e:
                            logger.error(f"获取文件失败: {e}，此消息段将被忽略。")
                        except BaseException as e:
                            logger.error(f"获取文件失败: {e}，此消息段将被忽略。")

            elif t == "reply":
                for m in m_group:
                    if not get_reply:
                        a = ComponentTypes[t](**m["data"])
                        abm.message.append(a)
                    else:
                        try:
                            reply_event_data = await self._bot.call_action(
                                action="get_msg",
                                message_id=int(m["data"]["id"]),
                                **routing_params,
                            )
                            # 添加必要的 post_type 字段，防止 Event.from_payload 报错
                            reply_event_data["post_type"] = "message"
                            new_event = Event.from_payload(reply_event_data)
                            if not new_event:
                                logger.error(
                                    f"无法从回复消息数据构造 Event 对象: {reply_event_data}",
                                )
                                continue
                            abm_reply = await self._convert_handle_message_event(
                                new_event,
                                get_reply=False,
                            )

                            reply_seg = Reply(
                                id=abm_reply.message_id,
                                chain=abm_reply.message,
                                sender_id=abm_reply.sender.user_id,
                                sender_nickname=abm_reply.sender.nickname,
                                time=abm_reply.timestamp,
                                message_str=abm_reply.message_str,
                                text=abm_reply.message_str,  # for compatibility
                                qq=abm_reply.sender.user_id,  # for compatibility
                            )

                            abm.message.append(reply_seg)
                        except BaseException as e:
                            logger.error(f"获取引用消息失败: {e}。")
                            a = ComponentTypes[t](**m["data"])
                            abm.message.append(a)
            elif t == "at":
                first_at_self_processed = False
                # Accumulate @ mention text for efficient concatenation
                at_parts = []

                for m in m_group:
                    try:
                        if m["data"]["qq"] == "all":
                            abm.message.append(At(qq="all", name="全体成员"))
                            continue

                        at_info = await self._bot.call_action(
                            action="get_group_member_info",
                            group_id=event.group_id,
                            user_id=int(m["data"]["qq"]),
                            no_cache=False,
                            **routing_params,
                        )
                        if at_info:
                            nickname = at_info.get("card", "")
                            if nickname == "":
                                at_info = await self._bot.call_action(
                                    action="get_stranger_info",
                                    user_id=int(m["data"]["qq"]),
                                    no_cache=False,
                                    **routing_params,
                                )
                                nickname = at_info.get("nick", "") or at_info.get(
                                    "nickname",
                                    "",
                                )
                            is_at_self = str(m["data"]["qq"]) in {abm.self_id, "all"}

                            abm.message.append(
                                At(
                                    qq=m["data"]["qq"],
                                    name=nickname,
                                ),
                            )

                            if is_at_self and not first_at_self_processed:
                                # 第一个@是机器人，不添加到message_str
                                first_at_self_processed = True
                            else:
                                # 非第一个@机器人或@其他用户，添加到message_str
                                at_parts.append(f" @{nickname}({m['data']['qq']}) ")
                        else:
                            abm.message.append(At(qq=str(m["data"]["qq"]), name=""))
                    except ActionFailed as e:
                        logger.error(f"获取 @ 用户信息失败: {e}，此消息段将被忽略。")
                    except BaseException as e:
                        logger.error(f"获取 @ 用户信息失败: {e}，此消息段将被忽略。")

                message_str += "".join(at_parts)
            elif t in {"mface", "marketface"}:
                for m in m_group:
                    data = m.get("data", {}) or {}
                    image_url = ""
                    for key in (
                        "url",
                        "cdnurl",
                        "cdn_url",
                        "raw_url",
                        "origin_url",
                        "original_url",
                        "thumb",
                        "thumb_url",
                    ):
                        value = str(data.get(key) or "").strip()
                        if value.startswith(("http://", "https://")):
                            image_url = value
                            break
                    if not image_url:
                        for value in data.values():
                            candidate = str(value or "").strip()
                            if candidate.startswith(("http://", "https://")):
                                image_url = candidate
                                break
                    if image_url:
                        abm.message.append(Image(file=image_url, url=image_url))
                    else:
                        logger.warning(
                            "aiocqhttp: received %s without a downloadable image URL; "
                            "preserving it as text instead of dropping the message",
                            t,
                        )
                        abm.message.append(Plain(text="[QQ表情]"))
                        message_str += "[QQ表情]"
            elif t == "markdown":
                for m in m_group:
                    text = m["data"].get("markdown") or m["data"].get("content", "")
                    abm.message.append(Plain(text=text))
                    message_str += text
            else:
                for m in m_group:
                    try:
                        if t not in ComponentTypes:
                            logger.warning(
                                f"不支持的消息段类型，已忽略: {t}, data={m['data']}"
                            )
                            continue
                        a = ComponentTypes[t](**m["data"])
                        abm.message.append(a)
                    except Exception as e:
                        logger.exception(
                            f"消息段解析失败: type={t}, data={m['data']}. {e}"
                        )
                        continue

        abm.timestamp = int(time.time())
        abm.message_str = message_str
        abm.raw_message = event

        return abm

    def run(self) -> Awaitable[Any]:
        if not self.host or not self.port:
            logger.warning(
                "aiocqhttp: 未配置 ws_reverse_host 或 ws_reverse_port，将使用默认值：http://0.0.0.0:6199",
            )
            self.host = "0.0.0.0"
            self.port = 6199

        coro = self._bot.run_task(
            host=self.host,
            port=int(self.port),
            shutdown_trigger=self.shutdown_trigger_placeholder,
        )

        for handler in logging.root.handlers[:]:
            logging.root.removeHandler(handler)
        logging.getLogger("aiocqhttp").setLevel(logging.ERROR)
        self.shutdown_event = asyncio.Event()
        return coro

    async def terminate(self) -> None:
        if hasattr(self, "shutdown_event"):
            self.shutdown_event.set()
        await self._close_reverse_ws_connections()

    async def _close_reverse_ws_connections(self) -> None:
        api_clients = getattr(self._bot, "_wsr_api_clients", None)
        event_clients = getattr(self._bot, "_wsr_event_clients", None)

        ws_clients: set[Any] = set()
        if isinstance(api_clients, dict):
            ws_clients.update(api_clients.values())
        if isinstance(event_clients, set):
            ws_clients.update(event_clients)

        close_tasks: list[Awaitable[Any]] = []
        for ws in ws_clients:
            close_func = getattr(ws, "close", None)
            if not callable(close_func):
                continue
            try:
                close_result = close_func(code=1000, reason="Adapter shutdown")
            except TypeError:
                close_result = close_func()
            except Exception:
                continue

            if inspect.isawaitable(close_result):
                close_tasks.append(close_result)

        if close_tasks:
            await asyncio.gather(*close_tasks, return_exceptions=True)

        if isinstance(api_clients, dict):
            api_clients.clear()
        if isinstance(event_clients, set):
            event_clients.clear()

    async def shutdown_trigger_placeholder(self) -> None:
        await self.shutdown_event.wait()
        logger.info("aiocqhttp 适配器已被关闭")

    def meta(self) -> PlatformMetadata:
        return self.metadata

    def create_event(self, message: AstrBotMessage) -> AiocqhttpMessageEvent:
        """Creates an aiocqhttp message event.

        Args:
            message: AstrBot message object to wrap.

        Returns:
            Created aiocqhttp message event.
        """
        return AiocqhttpMessageEvent(
            message_str=message.message_str,
            message_obj=message,
            platform_meta=self.meta(),
            session_id=message.session_id,
            bot=self.bot,
        )

    async def handle_msg(self, message: AstrBotMessage) -> None:
        self.commit_event(self.create_event(message))

    def get_client(self) -> CQHttp:
        return self.bot
