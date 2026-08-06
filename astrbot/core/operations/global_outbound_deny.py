"""Final OneBot action boundary for explicit global outbound denial."""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import StrEnum

from astrbot.api import logger
from astrbot.core.operations.gate_b_lite_one_shot import GateBLiteOneShotAuthority

GLOBAL_OUTBOUND_DENY_ENV = "ASTRBOT_GLOBAL_OUTBOUND_DENY"

_READ_ONLY_ACTIONS = frozenset(
    {
        "get_login_info",
        "get_status",
        "get_version_info",
        "get_friend_list",
        "get_group_list",
        "get_group_info",
        "get_group_member_info",
        "get_group_member_list",
        "get_stranger_info",
        "get_msg",
        "get_forward_msg",
        "get_group_file_url",
        "get_private_file_url",
    }
)

_USER_VISIBLE_ACTIONS = frozenset(
    {
        "send_msg",
        "send_private_msg",
        "send_group_msg",
        "send_group_forward_msg",
        "send_private_forward_msg",
        "send_flash_msg",
        "send_online_file",
        "send_online_folder",
        "send_like",
        "set_msg_emoji_like",
        "delete_msg",
        "set_group_kick",
        "set_group_ban",
        "set_group_whole_ban",
        "set_group_admin",
        "set_group_anonymous_ban",
        "set_group_card",
        "set_group_name",
        "set_group_leave",
        "set_group_special_title",
        "set_friend_add_request",
        "set_group_add_request",
        "upload_group_file",
        "delete_group_file",
        "create_group_file_folder",
        "delete_group_folder",
        "set_group_portrait",
        "set_qq_profile",
    }
)

_TRANSPORT_INTERNAL_ACTIONS = frozenset({"heartbeat", "ack", "get_status_update"})


class OneBotActionCategory(StrEnum):
    """Sanitized categories used by the global OneBot action policy."""

    USER_VISIBLE_SEND = "USER_VISIBLE_SEND"
    USER_VISIBLE_MUTATION = "USER_VISIBLE_MUTATION"
    NON_USER_VISIBLE_QUERY = "NON_USER_VISIBLE_QUERY"
    TRANSPORT_INTERNAL = "TRANSPORT_INTERNAL"
    UNKNOWN = "UNKNOWN"
    READ_ONLY = "NON_USER_VISIBLE_QUERY"
    USER_VISIBLE = "USER_VISIBLE_SEND"


@dataclass(frozen=True)
class GlobalOutboundDenyCounters:
    """Immutable sanitized action-policy counters for the current process."""

    outbound_attempt_count: int
    outbound_denied_count: int
    network_send_call_count: int
    read_only_action_allowed_count: int
    unknown_action_denied_count: int


class GlobalOutboundDeniedError(RuntimeError):
    """Raise when the final OneBot boundary rejects a visible action."""

    status = "DENIED_BY_GLOBAL_OUTBOUND_POLICY"

    def __init__(self) -> None:
        super().__init__(self.status)


class UnboundUserVisibleOutboundError(RuntimeError):
    """Raise when a user-event action lacks a claimed response bundle."""

    status = "DENIED_UNBOUND_USER_VISIBLE_OUTBOUND"

    def __init__(self) -> None:
        super().__init__(self.status)


class GlobalOutboundDenyPolicy:
    """Classify OneBot actions and deny unsafe actions before network I/O."""

    def __init__(
        self, gate_b_lite_authority: GateBLiteOneShotAuthority | None = None
    ) -> None:
        raw_value = os.environ.get(GLOBAL_OUTBOUND_DENY_ENV, "").strip()
        self.enabled = raw_value not in {"", "0"}
        self._invalid_value = raw_value not in {"", "0", "1"}
        self._outbound_attempt_count = 0
        self._outbound_denied_count = 0
        self._network_send_call_count = 0
        self._read_only_action_allowed_count = 0
        self._unknown_action_denied_count = 0
        self._gate_b_lite_authority = gate_b_lite_authority
        if self._invalid_value:
            logger.warning(
                "global_outbound_policy=INVALID_VALUE_DENY timestamp_present=true"
            )

    @staticmethod
    def classify(action: str) -> OneBotActionCategory:
        """Classify an action using explicit read-only and side-effect allowlists.

        Args:
            action: The OneBot action name requested by the caller.

        Returns:
            The safe category for policy enforcement.
        """

        if action in _READ_ONLY_ACTIONS:
            return OneBotActionCategory.NON_USER_VISIBLE_QUERY
        if action in _TRANSPORT_INTERNAL_ACTIONS:
            return OneBotActionCategory.TRANSPORT_INTERNAL
        if action in {
            "send_msg",
            "send_private_msg",
            "send_group_msg",
            "send_group_forward_msg",
            "send_private_forward_msg",
            "send_flash_msg",
            "send_online_file",
            "send_online_folder",
            "upload_group_file",
        }:
            return OneBotActionCategory.USER_VISIBLE_SEND
        if action in _USER_VISIBLE_ACTIONS:
            return OneBotActionCategory.USER_VISIBLE_MUTATION
        return OneBotActionCategory.UNKNOWN

    def authorize(
        self, action: str, *, params: dict | None = None
    ) -> OneBotActionCategory:
        """Allow only explicitly read-only actions while global denial is active.

        Args:
            action: The OneBot action name requested by the caller.
            params: Opaque parameters used only to match the one-shot permit.

        Returns:
            The action category when the action may proceed.

        Raises:
            GlobalOutboundDeniedError: When global denial blocks the action.
        """

        category = self.classify(action)
        if category is OneBotActionCategory.UNKNOWN:
            self._outbound_attempt_count += 1
            self._outbound_denied_count += 1
            self._unknown_action_denied_count += 1
            logger.warning(
                "global_outbound_policy decision=DENY action_category=UNKNOWN "
                "timestamp_present=true"
            )
            raise GlobalOutboundDeniedError()
        if not self.enabled:
            return category
        if category in {
            OneBotActionCategory.NON_USER_VISIBLE_QUERY,
            OneBotActionCategory.TRANSPORT_INTERNAL,
        }:
            self._read_only_action_allowed_count += 1
            return category
        if (
            category is OneBotActionCategory.USER_VISIBLE_SEND
            and self._gate_b_lite_authority is not None
            and self._gate_b_lite_authority.claim_if_matching(action, params or {})
        ):
            return category
        self._outbound_attempt_count += 1
        self._outbound_denied_count += 1
        if category is OneBotActionCategory.UNKNOWN:
            self._unknown_action_denied_count += 1
        logger.warning(
            "global_outbound_policy decision=DENY action_category=%s "
            "timestamp_present=true",
            category.value,
        )
        raise GlobalOutboundDeniedError()

    def complete_one_shot_action(self, succeeded: bool) -> None:
        """Close a consumed Lite permit after its sole network call.

        Args:
            succeeded: Whether the raw terminal Action returned normally.
        """

        if self._gate_b_lite_authority is not None:
            self._gate_b_lite_authority.complete_current_claim(succeeded)

    def record_network_send_call(self, category: OneBotActionCategory) -> None:
        """Record a user-visible network call only when normal mode permits it.

        Args:
            category: The already-authorized action category.
        """

        if category in {
            OneBotActionCategory.USER_VISIBLE_SEND,
            OneBotActionCategory.USER_VISIBLE_MUTATION,
        }:
            self._network_send_call_count += 1

    def snapshot(self) -> GlobalOutboundDenyCounters:
        """Return a sanitized immutable counter snapshot for the current process.

        Returns:
            The policy counters without action parameters or message content.
        """

        return GlobalOutboundDenyCounters(
            outbound_attempt_count=self._outbound_attempt_count,
            outbound_denied_count=self._outbound_denied_count,
            network_send_call_count=self._network_send_call_count,
            read_only_action_allowed_count=self._read_only_action_allowed_count,
            unknown_action_denied_count=self._unknown_action_denied_count,
        )
