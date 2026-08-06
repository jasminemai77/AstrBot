"""The sole envelope-bound platform outbound boundary for controlled Gates."""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from astrbot.core.message.message_event_result import MessageChain
from astrbot.core.operations.frozen_campaign_contract_authority import (
    FrozenCampaignContractAuthority,
)
from astrbot.core.operations.safe_config_loader import compute_private_target_hash
from astrbot.core.platform.message_session import MessageSession
from astrbot.core.platform.message_type import MessageType

_ENVELOPE_CAPABILITY = object()
_GATE3_FACTORY_CAPABILITY = object()


def _gate3_factory_capability() -> object:
    """Return the private capability reserved for the fixed Gate 3 facade."""

    return _GATE3_FACTORY_CAPABILITY


class OutboundPurpose(StrEnum):
    """Distinct, non-interchangeable controlled delivery purposes."""

    GATE3_CANARY = "GATE3_CANARY"
    GATE5_LIMITED_RESPONSE = "GATE5_LIMITED_RESPONSE"


class ControlledOutboundState(StrEnum):
    """The one-way lifecycle of a validated envelope."""

    NEW = "NEW"
    CONSUMED = "CONSUMED"


class ControlledOutboundResult(StrEnum):
    """Redacted result after the controlled platform boundary."""

    CONFIRMED = "CONFIRMED"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True, slots=True)
class ValidatedOutboundEnvelope:
    """In-memory-only outbound capability created by the controlled factory."""

    purpose: OutboundPurpose
    authority_fingerprint: str
    campaign_hash: str
    runtime_instance_hash: str
    platform_binding_hash: str
    sender_binding_hash: str
    target_hash: str
    response_constraints_hash: str
    event_hash: str
    contract_hash: str
    response_hash: str
    response_length: int
    validated_at: datetime
    expires_at: datetime
    _target: str = field(repr=False)
    _response: str = field(repr=False)
    _capability: object = field(repr=False)
    _authority: FrozenCampaignContractAuthority | None = field(repr=False)
    state: ControlledOutboundState = ControlledOutboundState.NEW

    def __post_init__(self) -> None:
        """Reject unvalidated, expired-at-creation, or malformed envelopes.

        Raises:
            ValueError: If construction was not performed by the factory.
        """

        if self._capability is not _ENVELOPE_CAPABILITY:
            raise ValueError("validated envelope factory capability is required")
        if self.validated_at.tzinfo is None or self.expires_at.tzinfo is None:
            raise ValueError("validated envelope timestamps must be timezone-aware")
        if not self._response or self._response.isspace() or self.response_length <= 0:
            raise ValueError("validated response must be visible")
        if self.response_hash != hashlib.sha256(self._response.encode()).hexdigest():
            raise ValueError("validated response binding is invalid")
        if self.purpose is OutboundPurpose.GATE5_LIMITED_RESPONSE:
            try:
                target_hash = compute_private_target_hash(self._target)
            except ValueError as exc:
                raise ValueError("validated target binding is invalid") from exc
        else:
            target_hash = hashlib.sha256(self._target.encode()).hexdigest()
        if self.target_hash != target_hash:
            raise ValueError("validated target binding is invalid")

    def _consume(self, capability: object) -> None:
        """Atomically mark this private capability consumed at the send boundary.

        Args:
            capability: Module-private authority held only by the sender.

        Raises:
            PermissionError: If a non-sender attempts to consume the envelope.
        """

        if capability is not _ENVELOPE_CAPABILITY:
            raise PermissionError("controlled sender capability is required")
        if self.state is not ControlledOutboundState.NEW:
            raise PermissionError("controlled outbound envelope is unavailable")
        object.__setattr__(self, "state", ControlledOutboundState.CONSUMED)


class ValidatedOutboundEnvelopeFactory:
    """Create the only usable outbound envelopes from controlled inputs."""

    @staticmethod
    def _gate3_canary(
        *,
        capability: object,
        target: str,
        response: str,
        runtime_instance_hash: str,
        platform_binding_hash: str,
        sender_binding_hash: str,
        contract_hash: str,
    ) -> ValidatedOutboundEnvelope:
        """Create a Gate 3 envelope only for the fixed sender facade."""

        if capability is not _GATE3_FACTORY_CAPABILITY:
            raise ValueError("Gate 3 fixed facade capability is required")

        return ValidatedOutboundEnvelopeFactory._create(
            purpose=OutboundPurpose.GATE3_CANARY,
            authority_fingerprint=hashlib.sha256(b"gate3-fixed-authority").hexdigest(),
            campaign_hash=hashlib.sha256(b"gate3-fixed-campaign").hexdigest(),
            target=target,
            response=response,
            runtime_instance_hash=runtime_instance_hash,
            platform_binding_hash=platform_binding_hash,
            sender_binding_hash=sender_binding_hash,
            event_hash=hashlib.sha256(b"gate3-fixed-event").hexdigest(),
            contract_hash=contract_hash,
            response_constraints_hash=hashlib.sha256(
                b"gate3-fixed-response-constraints"
            ).hexdigest(),
            authority=None,
        )

    @staticmethod
    def gate5_response(
        response: Any, authority: FrozenCampaignContractAuthority
    ) -> ValidatedOutboundEnvelope:
        """Create a Gate 5 envelope only from a successful validator result.

        Args:
            response: A private successful validation result.

        Returns:
            One bound, in-memory-only outbound envelope.

        Raises:
            ValueError: If the validator capability or result is invalid.
        """

        from astrbot.core.operations.bounded_agent_response import (
            ValidatedBoundedResponse,
        )

        if (
            not isinstance(response, ValidatedBoundedResponse)
            or not response.belongs_to(authority)
            or not authority.matches(
                authority_fingerprint=response.authority_fingerprint,
                campaign_hash=response.campaign_hash,
                contract_hash=response.contract_hash,
                target_hash=response.target_hash,
                response_constraints_hash=response.response_constraints_hash,
            )
        ):
            raise ValueError("successful response validation is required")
        return ValidatedOutboundEnvelopeFactory._create(
            purpose=OutboundPurpose.GATE5_LIMITED_RESPONSE,
            authority_fingerprint=response.authority_fingerprint,
            campaign_hash=response.campaign_hash,
            target=response._target,
            response=response._response,
            runtime_instance_hash=response.runtime_instance_hash,
            platform_binding_hash=response.platform_binding_hash,
            sender_binding_hash=response.sender_binding_hash,
            event_hash=response.event_hash,
            contract_hash=response.contract_hash,
            response_constraints_hash=response.response_constraints_hash,
            authority=authority,
        )

    @staticmethod
    def _create(
        *,
        purpose: OutboundPurpose,
        authority_fingerprint: str,
        campaign_hash: str,
        target: str,
        response: str,
        runtime_instance_hash: str,
        platform_binding_hash: str,
        sender_binding_hash: str,
        event_hash: str,
        contract_hash: str,
        response_constraints_hash: str,
        authority: FrozenCampaignContractAuthority | None,
    ) -> ValidatedOutboundEnvelope:
        """Create one short-lived envelope from already-bound private values."""

        now = datetime.now(UTC)
        target_hash = (
            compute_private_target_hash(target)
            if purpose is OutboundPurpose.GATE5_LIMITED_RESPONSE
            else hashlib.sha256(target.encode()).hexdigest()
        )
        return ValidatedOutboundEnvelope(
            purpose=purpose,
            authority_fingerprint=authority_fingerprint,
            campaign_hash=campaign_hash,
            runtime_instance_hash=runtime_instance_hash,
            platform_binding_hash=platform_binding_hash,
            sender_binding_hash=sender_binding_hash,
            target_hash=target_hash,
            response_constraints_hash=response_constraints_hash,
            event_hash=event_hash,
            contract_hash=contract_hash,
            response_hash=hashlib.sha256(response.encode()).hexdigest(),
            response_length=len(response),
            validated_at=now,
            expires_at=now + timedelta(seconds=15),
            _target=target,
            _response=response,
            _capability=_ENVELOPE_CAPABILITY,
            _authority=authority,
        )


class ControlledOutboundSender:
    """Perform the sole envelope-bound production platform send call."""

    def __init__(
        self,
        manager: Any,
        platform: Any,
        *,
        runtime_instance_hash_supplier: Any,
        platform_binding_hash_supplier: Any,
        sender_binding_hash_supplier: Any,
        mode_controller: Any,
        authority: FrozenCampaignContractAuthority | None = None,
        campaign_active_supplier: Any = None,
    ) -> None:
        self._manager = manager
        self._platform = platform
        self._runtime_instance_hash_supplier = runtime_instance_hash_supplier
        self._platform_binding_hash_supplier = platform_binding_hash_supplier
        self._sender_binding_hash_supplier = sender_binding_hash_supplier
        self._mode_controller = mode_controller
        self._authority = authority
        self._campaign_active_supplier = campaign_active_supplier
        self._wait_for = asyncio.wait_for
        self._manager_identity = id(manager)
        self._platform_identity = id(platform)
        self._platform_id = platform.meta().id

    def assert_sendable(self, envelope: ValidatedOutboundEnvelope) -> None:
        """Fail closed before claim or platform call when live bindings drift.

        Args:
            envelope: A factory-created outbound envelope.

        Raises:
            PermissionError: If mode, manager, platform, or envelope binding is
                not currently valid.
        """

        from astrbot.core.operations.mode_controller import OperationalMode
        from astrbot.core.platform.platform import PlatformStatus

        decision = self._mode_controller.authorize_outbound()
        mode_allowed = decision.allowed and (
            envelope.purpose is OutboundPurpose.GATE3_CANARY
            or decision.mode is OperationalMode.LIMITED_PRODUCTION
        )
        try:
            platform_current = (
                id(self._manager) == self._manager_identity
                and id(self._platform) == self._platform_identity
                and self._platform in self._manager.get_insts()
                and self._manager.gate3d_connected_aiocqhttp() is self._platform
                and self._platform.status is PlatformStatus.RUNNING
                and self._platform.meta().name == "aiocqhttp"
                and self._platform.meta().id == self._platform_id
            )
        except (AttributeError, TypeError):
            platform_current = False
        authority_current = envelope.purpose is OutboundPurpose.GATE3_CANARY or (
            self._authority is not None
            and self._campaign_active_supplier is not None
            and bool(self._campaign_active_supplier())
            and self._authority.matches(
                authority_fingerprint=envelope.authority_fingerprint,
                campaign_hash=envelope.campaign_hash,
                contract_hash=envelope.contract_hash,
                target_hash=envelope.target_hash,
                response_constraints_hash=envelope.response_constraints_hash,
            )
            and envelope._authority is self._authority
        )
        if envelope.purpose is OutboundPurpose.GATE5_LIMITED_RESPONSE:
            try:
                target_hash = compute_private_target_hash(envelope._target)
            except ValueError:
                target_hash = ""
        else:
            target_hash = hashlib.sha256(envelope._target.encode()).hexdigest()
        if (
            envelope.state is not ControlledOutboundState.NEW
            or envelope.expires_at <= datetime.now(UTC)
            or not mode_allowed
            or not platform_current
            or not authority_current
            or envelope.runtime_instance_hash != self._runtime_instance_hash_supplier()
            or envelope.platform_binding_hash != self._platform_binding_hash_supplier()
            or envelope.sender_binding_hash != self._sender_binding_hash_supplier()
            or envelope.target_hash != target_hash
            or envelope.response_hash
            != hashlib.sha256(envelope._response.encode()).hexdigest()
            or envelope.response_length != len(envelope._response)
        ):
            raise PermissionError("controlled outbound envelope is unavailable")

    async def send_envelope(
        self, envelope: ValidatedOutboundEnvelope
    ) -> ControlledOutboundResult:
        """Revalidate then make exactly one platform send call for an envelope.

        Args:
            envelope: A factory-created, not-yet-consumed envelope.

        Returns:
            `CONFIRMED` or conservative `UNKNOWN` after the platform boundary.

        Raises:
            PermissionError: If any pre-boundary invariant rejects the send.
        """

        self.assert_sendable(envelope)
        envelope._consume(_ENVELOPE_CAPABILITY)
        try:
            await self._wait_for(
                self._platform.send_by_session(
                    MessageSession(
                        self._platform.meta().id,
                        MessageType.GROUP_MESSAGE,
                        envelope._target,
                    ),
                    MessageChain().message(envelope._response),
                ),
                timeout=15,
            )
        except Exception:
            if envelope.purpose is OutboundPurpose.GATE3_CANARY:
                raise
            return ControlledOutboundResult.UNKNOWN
        return ControlledOutboundResult.CONFIRMED
