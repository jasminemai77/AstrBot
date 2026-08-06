"""Production-pipeline-only, fail-closed Gate 5B explicit wake ingress."""

from __future__ import annotations

import hashlib
from enum import StrEnum
from time import time
from typing import Any

from astrbot.core.operations.bounded_agent_response import BoundedResponseInput
from astrbot.core.operations.bounded_agent_response_provider import (
    BoundedAgentResponseProvider,
)
from astrbot.core.operations.frozen_campaign_contract_authority import (
    FrozenCampaignContractAuthority,
)
from astrbot.core.operations.limited_campaign_activation_service import (
    LimitedCampaignActivationService,
)
from astrbot.core.operations.limited_campaign_runtime import (
    ExplicitWakeEvent,
    LimitedCampaignState,
)
from astrbot.core.operations.mode_controller import OperationalMode


class ExplicitWhitelistWakeResult(StrEnum):
    """Redacted ingress outcomes before any controlled sender boundary."""

    REJECTED_CAMPAIGN_INACTIVE = "REJECTED_CAMPAIGN_INACTIVE"
    REJECTED_EVENT_NOT_CURRENT = "REJECTED_EVENT_NOT_CURRENT"
    REJECTED_TARGET = "REJECTED_TARGET"
    REJECTED_PLATFORM = "REJECTED_PLATFORM"
    REJECTED_REPLAY = "REJECTED_REPLAY"
    REJECTED_RESPONSE_UNAVAILABLE = "REJECTED_RESPONSE_UNAVAILABLE"
    FORWARDED = "FORWARDED"


class ExplicitWhitelistWakeIngress:
    """Forward only current live white-list events through the owned Runtime Path."""

    def __init__(
        self,
        authority: FrozenCampaignContractAuthority,
        activation_service: LimitedCampaignActivationService,
        runtime_path: Any,
        *,
        platform_supplier,
        runtime_instance_hash_supplier,
        platform_binding_hash_supplier,
        sender_binding_hash_supplier,
        target_supplier,
        response_provider: BoundedAgentResponseProvider | None = None,
        maximum_event_age_seconds: int = 30,
    ) -> None:
        """Bind the ingress to lifecycle-owned production objects.

        Args:
            authority: Sole frozen Campaign authority.
            activation_service: Sole Lifecycle-owned activation boundary.
            runtime_path: Sole Lifecycle-owned Campaign Runtime Path.
            platform_supplier: Returns the current connected platform instance.
            runtime_instance_hash_supplier: Reads the current runtime binding.
            platform_binding_hash_supplier: Reads the current platform binding.
            sender_binding_hash_supplier: Reads the current sender binding.
            target_supplier: Reads the sole current private whitelist target.
            response_provider: Lifecycle-owned bounded candidate provider.
            maximum_event_age_seconds: Maximum permitted pipeline event age.
        """

        self._authority = authority
        self._activation_service = activation_service
        self._runtime_path = runtime_path
        self._platform_supplier = platform_supplier
        self._runtime_instance_hash_supplier = runtime_instance_hash_supplier
        self._platform_binding_hash_supplier = platform_binding_hash_supplier
        self._sender_binding_hash_supplier = sender_binding_hash_supplier
        self._target_supplier = target_supplier
        self._response_provider = response_provider
        self._maximum_event_age_seconds = maximum_event_age_seconds
        self._accepted_event_hashes: set[str] = set()

    async def ingest(self, event: Any) -> ExplicitWhitelistWakeResult:
        """Inspect one EventBus-delivered event without changing ordinary flow.

        Args:
            event: Current production queue event supplied by EventBus.

        Returns:
            Whether the event was safely rejected or forwarded once.
        """

        campaign = self._runtime_path.campaign
        if (
            campaign.state is not LimitedCampaignState.ACTIVE
            or self._runtime_path.mode_controller.mode
            is not OperationalMode.LIMITED_PRODUCTION
        ):
            return ExplicitWhitelistWakeResult.REJECTED_CAMPAIGN_INACTIVE
        created_at = getattr(event, "created_at", 0)
        platform = self._platform_supplier()
        if (
            platform is None
            or not isinstance(created_at, (int, float))
            or created_at > time()
            or time() - created_at > self._maximum_event_age_seconds
            or getattr(event, "is_at_or_wake_command", False) is not True
            or getattr(event, "is_wake", False) is not True
            or getattr(event, "get_platform_name", lambda: "")() != "aiocqhttp"
            or getattr(event, "get_platform_id", lambda: "")() != platform.meta().id
        ):
            return ExplicitWhitelistWakeResult.REJECTED_EVENT_NOT_CURRENT
        target = str(getattr(event, "get_group_id", lambda: "")())
        if not target or target != self._target_supplier():
            return ExplicitWhitelistWakeResult.REJECTED_TARGET
        event_identity = str(
            getattr(getattr(event, "message_obj", None), "message_id", "")
        ).strip()
        if not event_identity:
            return ExplicitWhitelistWakeResult.REJECTED_EVENT_NOT_CURRENT
        event_hash = hashlib.sha256(
            f"{platform.meta().id}:{target}:{event_identity}".encode()
        ).hexdigest()
        if event_hash in self._accepted_event_hashes:
            await self._activation_service.revoke_for_binding_change()
            return ExplicitWhitelistWakeResult.REJECTED_REPLAY
        if not self._runtime_path.platform_binding_current_supplier():
            await self._activation_service.revoke_for_binding_change()
            return ExplicitWhitelistWakeResult.REJECTED_PLATFORM
        self._accepted_event_hashes.add(event_hash)
        event.stop_event()
        if self._response_provider is None:
            return ExplicitWhitelistWakeResult.REJECTED_RESPONSE_UNAVAILABLE
        candidate = await self._response_provider.generate_candidate(event, event_hash)
        if candidate is None:
            return ExplicitWhitelistWakeResult.REJECTED_RESPONSE_UNAVAILABLE
        response = candidate.consume_for_runtime(self._authority, event_hash)
        if response is None:
            return ExplicitWhitelistWakeResult.REJECTED_RESPONSE_UNAVAILABLE
        explicit_event = ExplicitWakeEvent(
            event_hash=event_hash,
            target_hash=self._authority.expected_target_hash,
            current_user_event=True,
            explicit_wake=True,
            whitelisted=True,
        )
        response_input = BoundedResponseInput(
            explicit_current_wake=True,
            event_already_sent=False,
            response_generated_for_current_event=True,
            response_is_background=False,
            target=target,
            event_hash=event_hash,
            observed_campaign_hash=self._authority.expected_campaign_hash,
            observed_contract_hash=self._authority.expected_contract_hash,
            observed_target_hash=self._authority.expected_target_hash,
            observed_response_constraints_hash=(
                self._authority.expected_response_constraints_hash
            ),
            observed_trigger_mode=self._authority.expected_trigger_mode,
            observed_response_mode=self._authority.expected_response_mode,
            runtime_instance_hash=self._runtime_instance_hash_supplier(),
            platform_binding_hash=self._platform_binding_hash_supplier(),
            sender_binding_hash=self._sender_binding_hash_supplier(),
        )
        await self._runtime_path.execute(explicit_event, response, response_input)
        return ExplicitWhitelistWakeResult.FORWARDED
