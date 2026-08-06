"""Small async client for the independent local NapCat OneBot peer."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import Any

import httpx
import websockets

from .config import CanaryConfig
from .models import OneBotReplyEvent, OneBotSendResult
from .redaction import mask_account, stable_hash


class OneBotClient:
    """HTTP sender and WebSocket listener for the local test QQ only."""

    def __init__(self, config: CanaryConfig) -> None:
        """Create the client with no persisted request headers.

        Args:
            config: Validated local peer settings.
        """
        self.config = config

    @property
    def _headers(self) -> dict[str, str]:
        """Build local authorization headers only at request time.

        Returns:
            Header mapping for NapCat, never written to artifacts.
        """
        return (
            {"Authorization": f"Bearer {self.config.peer_token}"}
            if self.config.peer_token
            else {}
        )

    async def action(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Call one HTTP OneBot action and return its JSON body.

        Args:
            action: OneBot action name.
            payload: JSON action payload.

        Returns:
            Decoded OneBot JSON response.

        Raises:
            RuntimeError: If the peer rejects or returns invalid action data.
        """
        timeout = httpx.Timeout(self.config.send_timeout_seconds)
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                f"{self.config.peer_http_url.rstrip('/')}/{action}",
                json=payload,
                headers=self._headers,
            )
            response.raise_for_status()
            body = response.json()
        if not isinstance(body, dict) or body.get("status") not in {None, "ok"}:
            raise RuntimeError(f"OneBot {action} returned a failed status")
        return body

    async def precheck(self) -> str:
        """Verify local peer reachability, identity, and OneBot status.

        Returns:
            The masked local test-account identity.

        Raises:
            RuntimeError: If the peer is not the configured test account or unhealthy.
        """
        login = await self.action("get_login_info", {})
        user_id = str((login.get("data") or {}).get("user_id", "")).strip()
        if user_id != self.config.test_qq:
            raise RuntimeError("PEER_LOGIN_ACCOUNT_MISMATCH")
        status = await self.action("get_status", {})
        online = (status.get("data") or {}).get("online")
        good = (status.get("data") or {}).get("good")
        if online is False or good is False:
            raise RuntimeError("PEER_HTTP_UNREACHABLE")
        return mask_account(user_id)

    async def verify_websocket(self) -> None:
        """Confirm that the local OneBot WebSocket endpoint accepts a connection.

        Raises:
            RuntimeError: If the endpoint cannot be connected.
        """
        try:
            async with asyncio.timeout(self.config.inbound_timeout_seconds):
                async with websockets.connect(
                    self.config.peer_ws_url,
                    additional_headers=self._headers,
                ):
                    return
        except Exception as exc:
            raise RuntimeError("PEER_WEBSOCKET_UNREACHABLE") from exc

    async def send_private_message(self, message: str) -> OneBotSendResult:
        """Send one real private QQ message from test QQ to the bot QQ.

        Args:
            message: Exact canary prompt.

        Returns:
            Redacted OneBot action result.
        """
        try:
            result = await self.action(
                "send_private_msg",
                {"user_id": self.config.bot_qq, "message": message},
            )
            message_id = (result.get("data") or {}).get("message_id")
            return OneBotSendResult(
                success=True,
                message_id_hash=stable_hash(message_id)
                if message_id is not None
                else None,
                completed_at=datetime.now(UTC).isoformat(),
            )
        except Exception as exc:
            return OneBotSendResult(success=False, error=type(exc).__name__)

    async def wait_for_reply(
        self, sent_at: datetime, timeout_seconds: int
    ) -> OneBotReplyEvent:
        """Wait for the first post-send private message from the bot QQ.

        Args:
            sent_at: UTC time after the send action completed.
            timeout_seconds: Maximum reply-correlation window.

        Returns:
            Filtered metadata and text of the first valid reply.

        Raises:
            RuntimeError: When the peer disconnects or no valid reply arrives.
        """
        disconnects = 0
        while disconnects < 2:
            try:
                async with asyncio.timeout(timeout_seconds):
                    async with websockets.connect(
                        self.config.peer_ws_url,
                        additional_headers=self._headers,
                    ) as websocket:
                        async for frame in websocket:
                            event = self._parse_reply(frame, sent_at)
                            if event is not None:
                                return event
            except TimeoutError as exc:
                raise RuntimeError("REPLY_TIMEOUT") from exc
            except RuntimeError:
                raise
            except Exception as exc:
                disconnects += 1
                if disconnects == 2:
                    raise RuntimeError("PEER_WEBSOCKET_DISCONNECTED") from exc
        raise RuntimeError("PEER_WEBSOCKET_DISCONNECTED")

    def _parse_reply(
        self, frame: str | bytes, sent_at: datetime
    ) -> OneBotReplyEvent | None:
        """Filter an incoming OneBot frame without retaining the raw frame.

        Args:
            frame: Raw WebSocket message from the local peer.
            sent_at: Timestamp before which messages are historical.

        Returns:
            A valid private bot reply, or ``None`` for ignored frames.
        """
        try:
            event = json.loads(frame)
        except (TypeError, json.JSONDecodeError):
            return None
        if (
            event.get("post_type") != "message"
            or event.get("message_type") != "private"
        ):
            return None
        sender = str((event.get("sender") or {}).get("user_id", "")).strip()
        if sender != self.config.bot_qq:
            return None
        timestamp = event.get("time")
        if isinstance(timestamp, (int, float)):
            event_time = datetime.fromtimestamp(timestamp, UTC)
            if event_time < sent_at:
                return None
        raw_message = event.get("raw_message") or event.get("message") or ""
        text = (
            raw_message
            if isinstance(raw_message, str)
            else "".join(
                str(item.get("data", {}).get("text", ""))
                for item in raw_message
                if isinstance(item, dict) and item.get("type") == "text"
            )
        )
        segments = (
            event.get("message") if isinstance(event.get("message"), list) else []
        )
        return OneBotReplyEvent(
            sender_hash=mask_account(sender),
            received_at=datetime.now(UTC).isoformat(),
            text=text,
            text_hash=stable_hash(text),
            image_count=sum(1 for item in segments if item.get("type") == "image"),
            quote_reply=any(item.get("type") == "reply" for item in segments),
        )
