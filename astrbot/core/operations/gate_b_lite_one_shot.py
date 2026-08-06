"""In-memory Lite Gate B permit for one fixed reply to the next inbound text."""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from threading import Lock
from time import time
from typing import Any

GATE_B_LITE_ONE_SHOT_ENV = "ASTRBOT_GATE_B_LITE_ONE_SHOT"
GATE_B_FIXED_REPLY = "\u6536\u5230\uff0c\u672c\u6b21\u53d7\u63a7\u56de\u590d\u9a8c\u8bc1\u6210\u529f\u3002"
_TTL_SECONDS = 60
_active_permit: ContextVar[GateBLiteOneShotPermit | None] = ContextVar(
    "gate_b_lite_active_permit", default=None
)
_active_claim: ContextVar[GateBLiteOneShotPermit | None] = ContextVar(
    "gate_b_lite_active_claim", default=None
)


def _digest(value: str) -> str:
    """Return a non-sensitive hash for one private binding value.

    Args:
        value: A current-process private value.

    Returns:
        A SHA-256 digest.
    """

    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _session_fingerprint(session_kind: str, session_id: str) -> str:
    """Hash one originating session without retaining its identifier.

    Args:
        session_kind: The OneBot session kind.
        session_id: The private source session identifier.

    Returns:
        The session binding digest.
    """

    return _digest(f"aiocqhttp:{session_kind}:{session_id}")


@dataclass(frozen=True, slots=True)
class GateBLiteOneShotPermit:
    """Private current-process binding for exactly one OneBot Action."""

    run_marker_hash: str
    authorization_nonce_hash: str
    event_fingerprint: str
    session_fingerprint: str
    armed_at: float
    expires_at: float
    fixed_content_digest: str
    remaining_budget: int = 1
    allowed_action_category: str = "PLAIN_TEXT_REPLY"
    allowed_platform: str = "aiocqhttp"
    retry_budget: int = 0


@dataclass(frozen=True, slots=True)
class GateBLiteOneShotReceipt:
    """Redacted terminal evidence for the only permitted network call."""

    authorization_nonce_hash: str
    network_call_count: int
    terminal_status: str


class GateBLiteOneShotAuthority:
    """Bind the first qualifying current-process OneBot inbound event once."""

    def __init__(self, current_run_marker: str) -> None:
        """Create an unarmed authority which expires within 60 seconds.

        Args:
            current_run_marker: Fresh private marker for this adapter instance.
        """

        armed_at = time()
        self._run_marker = current_run_marker
        self._lock = Lock()
        self._permit: GateBLiteOneShotPermit | None = None
        self._bound = False
        self._consumed = False
        self._receipt: GateBLiteOneShotReceipt | None = None
        self._armed_at = armed_at
        self._expires_at = armed_at + _TTL_SECONDS

    @property
    def ttl_seconds(self) -> int:
        """Return the fixed maximum authorization lifetime."""

        return _TTL_SECONDS

    @property
    def receipt(self) -> GateBLiteOneShotReceipt | None:
        """Return only redacted terminal evidence for this process."""

        return self._receipt

    @contextmanager
    def bind_first_qualifying_event(self, event: Any) -> Iterator[bool]:
        """Expose a permit only for the first current OneBot plain-text event.

        Args:
            event: The current raw aiocqhttp inbound event.

        Yields:
            Whether the caller owns the sole reply opportunity.
        """

        binding = self._event_binding(event)
        if binding is None:
            yield False
            return
        event_fingerprint, session_fingerprint = binding
        with self._lock:
            if self._bound or time() >= self._expires_at:
                permit = None
            else:
                self._bound = True
                permit = GateBLiteOneShotPermit(
                    run_marker_hash=_digest(self._run_marker),
                    authorization_nonce_hash=_digest(secrets.token_urlsafe(32)),
                    event_fingerprint=event_fingerprint,
                    session_fingerprint=session_fingerprint,
                    armed_at=self._armed_at,
                    expires_at=self._expires_at,
                    fixed_content_digest=_digest(GATE_B_FIXED_REPLY),
                )
                self._permit = permit
        if permit is None:
            yield False
            return
        token = _active_permit.set(permit)
        try:
            yield True
        finally:
            _active_permit.reset(token)

    def claim_if_matching(self, action: str, params: dict[str, Any]) -> bool:
        """Atomically consume the permit only for its exact original-session reply.

        Args:
            action: Final OneBot Action name.
            params: Opaque Action parameters checked without logging them.

        Returns:
            Whether this call owns the sole network attempt.
        """

        permit = _active_permit.get()
        if permit is None:
            return False
        with self._lock:
            if (
                permit is not self._permit
                or self._consumed
                or time() >= permit.expires_at
                or not self._matches_fixed_reply(permit, action, params)
            ):
                return False
            self._consumed = True
            _active_claim.set(permit)
            return True

    def complete_current_claim(self, succeeded: bool) -> None:
        """Record a redacted terminal result and permanently close the permit.

        Args:
            succeeded: Whether the one raw Action returned normally.
        """

        permit = _active_claim.get()
        if permit is None:
            return
        with self._lock:
            if permit is self._permit and self._receipt is None:
                self._receipt = GateBLiteOneShotReceipt(
                    authorization_nonce_hash=permit.authorization_nonce_hash,
                    network_call_count=1,
                    terminal_status=(
                        "ONE_SHOT_SEND_CONFIRMED"
                        if succeeded
                        else "ONE_SHOT_SEND_FAILED_NO_RETRY"
                    ),
                )
        _active_claim.set(None)

    def _event_binding(self, event: Any) -> tuple[str, str] | None:
        """Derive redacted source bindings from one strict plain-text event.

        Args:
            event: The current raw aiocqhttp inbound event.

        Returns:
            Event and session digests, or None for a non-qualifying event.
        """

        if not isinstance(event, dict) or event.get("post_type") != "message":
            return None
        message_type = event.get("message_type")
        if message_type == "group":
            session_kind, session_id = "group", event.get("group_id")
        elif message_type == "private":
            session_kind, session_id = "private", event.get("user_id")
        else:
            return None
        message = event.get("message")
        message_id = event.get("message_id")
        self_id = event.get("self_id")
        if (
            not isinstance(session_id, int | str)
            or not isinstance(message_id, int | str)
            or not isinstance(self_id, int | str)
            or not isinstance(message, list)
            or len(message) != 1
            or not isinstance(message[0], dict)
            or message[0].get("type") != "text"
            or not isinstance(message[0].get("data"), dict)
            or not isinstance(message[0]["data"].get("text"), str)
            or not message[0]["data"]["text"].strip()
        ):
            return None
        session_id_text = str(session_id)
        return (
            _digest(f"{self_id}:{message_id}:{session_kind}:{session_id_text}"),
            _session_fingerprint(session_kind, session_id_text),
        )

    @staticmethod
    def _matches_fixed_reply(
        permit: GateBLiteOneShotPermit, action: str, params: dict[str, Any]
    ) -> bool:
        """Verify fixed text, exact session, and OneBot Action category.

        Args:
            permit: The active current-process one-shot permit.
            action: Final OneBot Action name.
            params: Opaque OneBot parameters.

        Returns:
            Whether the terminal Action matches the one allowed reply.
        """

        if action == "send_group_msg":
            session_kind, session_id = "group", params.get("group_id")
        elif action == "send_private_msg":
            session_kind, session_id = "private", params.get("user_id")
        else:
            return False
        message = params.get("message")
        return (
            isinstance(session_id, int | str)
            and _session_fingerprint(session_kind, str(session_id))
            == permit.session_fingerprint
            and isinstance(message, list)
            and len(message) == 1
            and isinstance(message[0], dict)
            and message[0] == {"type": "text", "data": {"text": GATE_B_FIXED_REPLY}}
            and _digest(GATE_B_FIXED_REPLY) == permit.fixed_content_digest
        )


def gate_b_lite_enabled() -> bool:
    """Return whether all three explicit Lite controls are simultaneously enabled."""

    import os

    return (
        os.environ.get("ASTRBOT_GLOBAL_OUTBOUND_DENY", "").strip() == "1"
        and os.environ.get(GATE_B_LITE_ONE_SHOT_ENV, "").strip() == "1"
        and os.environ.get("ASTRBOT_GATE5B_COMPOSITION_ENABLED", "").strip() == "1"
    )
