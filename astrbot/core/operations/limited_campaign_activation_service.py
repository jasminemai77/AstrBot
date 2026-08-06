"""Lifecycle-owned, fail-closed activation boundary for Gate 5B."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from astrbot.core.operations.frozen_campaign_contract_authority import (
    FrozenCampaignContractAuthority,
)
from astrbot.core.operations.limited_campaign_runtime import (
    LimitedCampaignActivationCoordinator,
    LimitedCampaignState,
)


class LimitedCampaignActivationResult(StrEnum):
    """Redacted outcomes from the sole Campaign activation boundary."""

    ACTIVATION_REJECTED_AUTHORIZATION = "ACTIVATION_REJECTED_AUTHORIZATION"
    ACTIVATION_REJECTED_PLATFORM_NOT_CURRENT = (
        "ACTIVATION_REJECTED_PLATFORM_NOT_CURRENT"
    )
    ACTIVATION_REJECTED_PRECONDITION = "ACTIVATION_REJECTED_PRECONDITION"
    ACTIVATION_REJECTED_RESPONSE_PROVIDER_NOT_READY = (
        "ACTIVATION_REJECTED_RESPONSE_PROVIDER_NOT_READY"
    )
    ACTIVATION_COMMITTED = "ACTIVATION_COMMITTED"


@dataclass(frozen=True, slots=True, init=False)
class _AuthorityBoundActivationCapability:
    """In-memory capability minted only for one Lifecycle-owned service."""

    _service: LimitedCampaignActivationService
    _coordinator_capability: object
    authority_fingerprint: str

    @classmethod
    def _mint(
        cls,
        service: LimitedCampaignActivationService,
        coordinator_capability: object,
    ) -> _AuthorityBoundActivationCapability:
        """Mint one capability after Lifecycle composition.

        Args:
            service: Sole service that owns the activation boundary.
            coordinator_capability: Opaque capability returned by the coordinator.

        Returns:
            The private, authority-bound activation capability.
        """

        instance = object.__new__(cls)
        object.__setattr__(instance, "_service", service)
        object.__setattr__(instance, "_coordinator_capability", coordinator_capability)
        object.__setattr__(
            instance,
            "authority_fingerprint",
            service.authority.authority_fingerprint,
        )
        return instance


class LimitedCampaignActivationService:
    """Own the only future activation commit without accepting caller facts."""

    def __init__(
        self,
        authority: FrozenCampaignContractAuthority,
        coordinator: LimitedCampaignActivationCoordinator,
        mode_controller: Any,
        *,
        platform_binding_current_supplier,
        platform_connected_supplier,
        sender_binding_current_supplier,
        target_binding_current_supplier,
        runtime_instance_current_supplier,
        response_provider_ready_supplier,
    ) -> None:
        """Compose the service with Lifecycle-owned runtime suppliers.

        Args:
            authority: Sole frozen contract authority.
            coordinator: Sole lifecycle-owned campaign coordinator.
            mode_controller: Sole process-local mode authority.
            platform_binding_current_supplier: Reads the current platform binding.
            platform_connected_supplier: Reads the current connection state.
            sender_binding_current_supplier: Reads the current sender binding.
            target_binding_current_supplier: Reads the current target binding.
            runtime_instance_current_supplier: Reads the current runtime binding.
            response_provider_ready_supplier: Reads the candidate-provider binding.
        """

        self.authority = authority
        self._coordinator = coordinator
        self._mode_controller = mode_controller
        self._platform_binding_current_supplier = platform_binding_current_supplier
        self._platform_connected_supplier = platform_connected_supplier
        self._sender_binding_current_supplier = sender_binding_current_supplier
        self._target_binding_current_supplier = target_binding_current_supplier
        self._runtime_instance_current_supplier = runtime_instance_current_supplier
        self._response_provider_ready_supplier = response_provider_ready_supplier
        self._coordinator_capability = coordinator.bind_activation_service(self)
        self._activation_capability = _AuthorityBoundActivationCapability._mint(
            self, self._coordinator_capability
        )

    @property
    def entry_available(self) -> bool:
        """Return that the controlled entry exists without granting activation."""

        return True

    @property
    def activation_authorized(self) -> bool:
        """Return whether the campaign is currently and atomically active."""

        return self._coordinator.state is LimitedCampaignState.ACTIVE

    async def activate(self, capability: object) -> LimitedCampaignActivationResult:
        """Commit activation only after independently reading all live facts.

        Args:
            capability: Private authority-bound capability from controlled code.

        Returns:
            A redacted success or fail-closed rejection result.
        """

        if (
            not isinstance(capability, _AuthorityBoundActivationCapability)
            or capability._service is not self
            or capability._coordinator_capability is not self._coordinator_capability
            or capability.authority_fingerprint != self.authority.authority_fingerprint
        ):
            return LimitedCampaignActivationResult.ACTIVATION_REJECTED_AUTHORIZATION
        if not self._platform_binding_current_supplier():
            return (
                LimitedCampaignActivationResult.ACTIVATION_REJECTED_PLATFORM_NOT_CURRENT
            )
        if not self._response_provider_ready_supplier():
            return LimitedCampaignActivationResult.ACTIVATION_REJECTED_RESPONSE_PROVIDER_NOT_READY
        if (
            self._mode_controller.mode.value != "SHADOW"
            or self._coordinator.state is not LimitedCampaignState.INACTIVE
            or not self._platform_connected_supplier()
            or not self._sender_binding_current_supplier()
            or not self._target_binding_current_supplier()
            or not self._runtime_instance_current_supplier()
        ):
            return LimitedCampaignActivationResult.ACTIVATION_REJECTED_PRECONDITION
        if await self._coordinator._commit_activation(
            self,
            self._coordinator_capability,
            self._mode_controller,
            self.authority.authority_fingerprint,
        ):
            return LimitedCampaignActivationResult.ACTIVATION_COMMITTED
        return LimitedCampaignActivationResult.ACTIVATION_REJECTED_PRECONDITION

    async def revoke_for_binding_change(self) -> None:
        """Drain an active Campaign and return the mode to SHADOW.

        This is safe to call while inactive and cannot reactivate the Campaign.
        """

        if self._coordinator.state is LimitedCampaignState.ACTIVE:
            await self._coordinator.drain()
        if self._mode_controller.mode.value == "LIMITED_PRODUCTION":
            self._mode_controller.transition("SHADOW")
