"""Bounded Gate 5 response validation with no platform dependency."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from astrbot.core.operations.frozen_campaign_contract_authority import (
    FrozenCampaignContractAuthority,
)
from astrbot.core.operations.mode_controller import OperationalMode
from astrbot.core.operations.safe_config_loader import compute_private_target_hash


@dataclass(frozen=True, slots=True)
class BoundedResponseInput:
    """Current-event facts required before a bounded response can be used."""

    explicit_current_wake: bool
    event_already_sent: bool
    response_generated_for_current_event: bool
    response_is_background: bool
    target: str
    event_hash: str
    observed_campaign_hash: str
    observed_contract_hash: str
    observed_target_hash: str
    observed_response_constraints_hash: str
    observed_trigger_mode: str
    observed_response_mode: str
    runtime_instance_hash: str
    platform_binding_hash: str
    sender_binding_hash: str


@dataclass(frozen=True, slots=True, init=False)
class ValidatedBoundedResponse:
    """Private success result that can be converted into one envelope only."""

    authority_fingerprint: str
    campaign_hash: str
    event_hash: str
    contract_hash: str
    target_hash: str
    response_constraints_hash: str
    runtime_instance_hash: str
    platform_binding_hash: str
    sender_binding_hash: str
    response_hash: str
    response_length: int
    _target: str = field(repr=False)
    _response: str = field(repr=False)
    _expires_at: datetime = field(repr=False)
    _authority: FrozenCampaignContractAuthority = field(repr=False)
    _validator: BoundedAgentResponseValidator = field(repr=False)
    _validator_success_capability: object = field(repr=False)

    @classmethod
    def _from_validator(
        cls,
        validator: BoundedAgentResponseValidator,
        *,
        authority_fingerprint: str,
        campaign_hash: str,
        event_hash: str,
        contract_hash: str,
        target_hash: str,
        response_constraints_hash: str,
        runtime_instance_hash: str,
        platform_binding_hash: str,
        sender_binding_hash: str,
        response_hash: str,
        response_length: int,
        target: str,
        response: str,
    ) -> ValidatedBoundedResponse:
        """Mint one non-public success capability from a validated response.

        Args:
            validator: Validator that owns the private creation capability.
            authority_fingerprint: Current immutable authority fingerprint.
            campaign_hash: Authority-approved Campaign digest.
            event_hash: Current event digest.
            contract_hash: Authority-approved contract digest.
            target_hash: Authority-approved target digest.
            response_constraints_hash: Frozen response-policy digest.
            runtime_instance_hash: Current runtime binding digest.
            platform_binding_hash: Current platform binding digest.
            sender_binding_hash: Current sender binding digest.
            response_hash: Candidate response digest.
            response_length: Candidate response length.
            target: In-memory target only.
            response: In-memory bounded response only.

        Returns:
            An instance that only this validator can authenticate later.
        """

        instance = object.__new__(cls)
        values = {
            "authority_fingerprint": authority_fingerprint,
            "campaign_hash": campaign_hash,
            "event_hash": event_hash,
            "contract_hash": contract_hash,
            "target_hash": target_hash,
            "response_constraints_hash": response_constraints_hash,
            "runtime_instance_hash": runtime_instance_hash,
            "platform_binding_hash": platform_binding_hash,
            "sender_binding_hash": sender_binding_hash,
            "response_hash": response_hash,
            "response_length": response_length,
            "_target": target,
            "_response": response,
            "_expires_at": datetime.now(UTC) + timedelta(seconds=15),
            "_authority": validator._authority,
            "_validator": validator,
            "_validator_success_capability": validator._success_capability,
        }
        for name, value in values.items():
            object.__setattr__(instance, name, value)
        return instance

    @property
    def _is_validated_response(self) -> bool:
        """Return whether the factory capability and short TTL remain current."""

        return self._expires_at > datetime.now(UTC)

    def belongs_to(self, authority: FrozenCampaignContractAuthority) -> bool:
        """Return whether this success capability belongs to one authority.

        Args:
            authority: The authority passed to the next controlled boundary.

        Returns:
            Whether this validation was minted by exactly that instance.
        """

        return (
            self._authority is authority
            and self._validator._authority is authority
            and self._validator_success_capability
            is self._validator._success_capability
            and self._is_validated_response
        )


class BoundedAgentResponseValidator:
    """Validate one visible non-background response for one current event."""

    def __init__(
        self,
        authority: FrozenCampaignContractAuthority,
        *,
        campaign_active_supplier,
        mode_controller,
        platform_binding_current_supplier,
    ) -> None:
        """Bind this validator to one immutable production or test authority.

        Args:
            authority: Expected frozen Campaign contract binding.
            campaign_active_supplier: Reads the composed Campaign state.
            mode_controller: Reads the authoritative runtime mode.
            platform_binding_current_supplier: Reads the owned platform binding.
        """

        self._authority = authority
        self._success_capability = object()
        self._campaign_active_supplier = campaign_active_supplier
        self._mode_controller = mode_controller
        self._platform_binding_current_supplier = platform_binding_current_supplier

    def validate(
        self, response: str, context: BoundedResponseInput
    ) -> ValidatedBoundedResponse | None:
        """Return a private success result or fail closed without side effects."""

        try:
            target_hash = compute_private_target_hash(context.target)
        except ValueError:
            return None

        if (
            not self._campaign_active_supplier()
            or self._mode_controller.mode is not OperationalMode.LIMITED_PRODUCTION
            or not context.explicit_current_wake
            or context.event_already_sent
            or not context.response_generated_for_current_event
            or context.response_is_background
            or not self._platform_binding_current_supplier()
            or not response
            or response.isspace()
            or target_hash != context.observed_target_hash
            or context.observed_campaign_hash != self._authority.expected_campaign_hash
            or context.observed_contract_hash != self._authority.expected_contract_hash
            or context.observed_target_hash != self._authority.expected_target_hash
            or context.observed_response_constraints_hash
            != self._authority.expected_response_constraints_hash
            or context.observed_trigger_mode != self._authority.expected_trigger_mode
            or context.observed_response_mode != self._authority.expected_response_mode
        ):
            return None
        return ValidatedBoundedResponse._from_validator(
            self,
            authority_fingerprint=self._authority.authority_fingerprint,
            campaign_hash=context.observed_campaign_hash,
            event_hash=context.event_hash,
            contract_hash=context.observed_contract_hash,
            target_hash=context.observed_target_hash,
            response_constraints_hash=context.observed_response_constraints_hash,
            runtime_instance_hash=context.runtime_instance_hash,
            platform_binding_hash=context.platform_binding_hash,
            sender_binding_hash=context.sender_binding_hash,
            response_hash=hashlib.sha256(response.encode()).hexdigest(),
            response_length=len(response),
            target=context.target,
            response=response,
        )
