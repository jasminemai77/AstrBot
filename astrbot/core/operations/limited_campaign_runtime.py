"""Fail-closed Gate 5B campaign state, wake, claim, and receipt contracts."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from astrbot.core.operations.bounded_agent_response import (
    BoundedAgentResponseValidator,
    BoundedResponseInput,
)
from astrbot.core.operations.frozen_campaign_contract_authority import (
    FrozenCampaignContractAuthority,
)
from astrbot.core.operations.mode_controller import _limited_campaign_capability
from astrbot.core.platform.controlled_outbound_sender import (
    ControlledOutboundResult,
    ValidatedOutboundEnvelopeFactory,
)


class LimitedCampaignState(StrEnum):
    """The sole campaign lifecycle; process startup always resumes inactive."""

    INACTIVE = "INACTIVE"
    ARMED = "ARMED"
    ACTIVE = "ACTIVE"
    DRAINING = "DRAINING"
    TERMINAL = "TERMINAL"


class LimitedEventState(StrEnum):
    """One-event claim lifecycle."""

    ELIGIBLE = "ELIGIBLE"
    ARMED = "ARMED"
    CLAIMED = "CLAIMED"
    TERMINAL = "TERMINAL"


class LimitedTerminalState(StrEnum):
    """Permitted redacted terminal delivery results."""

    CONFIRMED = "CONFIRMED"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"
    REJECTED_BEFORE_SEND = "REJECTED_BEFORE_SEND"


@dataclass(frozen=True, slots=True)
class ExplicitWakeEvent:
    """The current explicit user wake facts without its raw user content."""

    event_hash: str
    target_hash: str
    current_user_event: bool
    explicit_wake: bool
    whitelisted: bool
    expired: bool = False
    replayed: bool = False
    background: bool = False


class ExplicitWakeEligibilityGuard:
    """Accept only a current explicit wake from the frozen whitelist target."""

    def evaluate(
        self,
        event: ExplicitWakeEvent,
        *,
        campaign_active: bool,
        runtime_limited: bool,
        target_hash: str,
        binding_current: bool,
        event_seen: bool,
    ) -> bool:
        """Return whether an event may advance to the atomic claim boundary."""

        return bool(
            campaign_active
            and runtime_limited
            and event.current_user_event
            and event.explicit_wake
            and event.whitelisted
            and not event.expired
            and not event.replayed
            and not event.background
            and event.target_hash == target_hash
            and binding_current
            and not event_seen
        )


class LimitedCampaignActivationCoordinator:
    """Own the only persistent Gate 5B campaign state and budget transition."""

    def __init__(
        self, authority: FrozenCampaignContractAuthority, state_path: Path
    ) -> None:
        self.authority = authority
        self.contract = authority.campaign_contract()
        self.state_path = state_path
        self._state = LimitedCampaignState.INACTIVE
        self._budget_remaining = self.contract.total_budget
        self._lock = asyncio.Lock()
        self._activation_service = None
        self._activation_capability: object | None = None

    @property
    def state(self) -> LimitedCampaignState:
        """Return the current campaign state without exposing persisted values."""

        return self._state

    @property
    def budget_remaining(self) -> int:
        """Return the non-negative campaign budget controlled by this owner."""

        return self._budget_remaining

    async def recover_on_startup(self) -> None:
        """Fail closed: persisted armed/active work always returns to inactive."""

        async with self._lock:
            self._state = LimitedCampaignState.INACTIVE
            self._write_state()

    async def arm_for_authorized_activation(self, authority_fingerprint: str) -> bool:
        """Reject the retired direct activation entrypoint.

        Args:
            authority_fingerprint: Opaque fingerprint read from the frozen authority.

        Returns:
            Whether the inactive campaign entered the armed state.
        """

        del authority_fingerprint
        return False

    async def activate_after_mode_transition(self, mode_controller: Any) -> bool:
        """Reject the retired direct activation entrypoint."""

        del mode_controller
        return False

    def bind_activation_service(self, service: object) -> object:
        """Bind the sole Lifecycle-owned activation service once.

        Args:
            service: Lifecycle-owned service that controls activation commits.

        Returns:
            An opaque capability understood only by this coordinator and service.

        Raises:
            RuntimeError: If a second service attempts to claim this coordinator.
        """

        if self._activation_service is not None:
            raise RuntimeError("limited campaign activation service already bound")
        self._activation_service = service
        self._activation_capability = object()
        return self._activation_capability

    async def _commit_activation(
        self,
        service: object,
        capability: object,
        mode_controller: Any,
        authority_fingerprint: str,
    ) -> bool:
        """Commit the Campaign and mode transition as one fail-closed boundary.

        Args:
            service: Sole service bound by Lifecycle composition.
            capability: Opaque coordinator capability owned by that service.
            mode_controller: Process-local operational mode authority.
            authority_fingerprint: Expected immutable authority fingerprint.

        Returns:
            Whether both campaign and mode became active together.
        """

        async with self._lock:
            if (
                service is not self._activation_service
                or capability is not self._activation_capability
                or authority_fingerprint != self.authority.authority_fingerprint
                or self._state is not LimitedCampaignState.INACTIVE
                or mode_controller.mode.value != "SHADOW"
            ):
                return False
            try:
                mode_controller._enter_limited_production(
                    _limited_campaign_capability()
                )
                self._state = LimitedCampaignState.ACTIVE
                self._write_state()
            except (OSError, PermissionError):
                self._state = LimitedCampaignState.INACTIVE
                try:
                    mode_controller.transition("SHADOW")
                    self._write_state()
                except (OSError, PermissionError):
                    pass
                return False
            return True

    async def drain(self) -> None:
        """Freeze all remaining budget after any safety condition."""

        async with self._lock:
            self._state = LimitedCampaignState.DRAINING
            self._write_state()

    def _write_state(self) -> None:
        """Atomically persist only redacted state and remaining budget."""

        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.state_path.with_suffix(".tmp")
        payload = json.dumps(
            {
                "state": self._state.value,
                "campaign_hash": self.contract.campaign_id_hash,
                "contract_hash": self.contract.contract_hash,
                "budget_remaining": self._budget_remaining,
            },
            sort_keys=True,
        )
        with temporary.open("x", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, self.state_path)


class LimitedCampaignClaimCoordinator:
    """Atomically deduplicate event claims with the campaign budget owner."""

    def __init__(self, campaign: LimitedCampaignActivationCoordinator) -> None:
        self._campaign = campaign
        self._seen_events: set[str] = set()
        self._claimed_events: set[str] = set()
        self._lock = asyncio.Lock()

    def event_seen(self, event_hash: str) -> bool:
        """Return whether an event has already reached the claim authority.

        Args:
            event_hash: Opaque event digest.

        Returns:
            Whether this event cannot be evaluated again.
        """

        return event_hash in self._seen_events or event_hash in self._claimed_events

    async def claim(self, event_hash: str) -> bool:
        """Atomically consume one event budget only for the first active claim."""

        async with self._lock:
            if event_hash in self._seen_events or event_hash in self._claimed_events:
                await self._campaign.drain()
                return False
            if (
                self._campaign.state is not LimitedCampaignState.ACTIVE
                or self._campaign.budget_remaining <= 0
            ):
                return False
            self._seen_events.add(event_hash)
            self._claimed_events.add(event_hash)
            self._campaign._budget_remaining -= 1
            self._campaign._write_state()
            return True

    async def terminalize_unknown(self, event_hash: str) -> None:
        """Keep a claimed event consumed and drain after uncertain delivery."""

        if event_hash in self._claimed_events:
            await self._campaign.drain()


class LimitedCampaignRuntimePath:
    """The only Gate 5 composition path; it never calls a platform directly."""

    def __init__(
        self,
        campaign: LimitedCampaignActivationCoordinator,
        claim_coordinator: LimitedCampaignClaimCoordinator,
        controlled_sender: Any,
        receipts_directory: Path,
        authority: FrozenCampaignContractAuthority,
        mode_controller: Any,
        platform_binding_current_supplier: Any,
    ) -> None:
        self.campaign = campaign
        self.claim_coordinator = claim_coordinator
        self.controlled_sender = controlled_sender
        self.receipts_directory = receipts_directory
        self.authority = authority
        self.mode_controller = mode_controller
        self.platform_binding_current_supplier = platform_binding_current_supplier
        self.validator = BoundedAgentResponseValidator(
            authority,
            campaign_active_supplier=lambda: (
                self.campaign.state is LimitedCampaignState.ACTIVE
            ),
            mode_controller=mode_controller,
            platform_binding_current_supplier=platform_binding_current_supplier,
        )
        self.eligibility_guard = ExplicitWakeEligibilityGuard()

    async def execute(
        self,
        event: ExplicitWakeEvent,
        response_text: str,
        response_input: BoundedResponseInput,
    ) -> LimitedTerminalState:
        """Execute one fake-or-controlled attempt after every pre-send check.

        The caller supplies a controlled sender; this path has no direct platform
        reference and produces a terminal receipt before returning.
        """

        eligibility = self.eligibility_guard.evaluate(
            event,
            campaign_active=self.campaign.state is LimitedCampaignState.ACTIVE,
            runtime_limited=self.mode_controller.mode.value == "LIMITED_PRODUCTION",
            target_hash=self.authority.expected_target_hash,
            binding_current=self.platform_binding_current_supplier(),
            event_seen=self.claim_coordinator.event_seen(event.event_hash),
        )
        if not eligibility:
            return LimitedTerminalState.REJECTED_BEFORE_SEND
        validated = self.validator.validate(response_text, response_input)
        if validated is None:
            return LimitedTerminalState.REJECTED_BEFORE_SEND
        envelope = ValidatedOutboundEnvelopeFactory.gate5_response(
            validated, self.authority
        )
        try:
            self.controlled_sender.assert_sendable(envelope)
        except PermissionError:
            return LimitedTerminalState.REJECTED_BEFORE_SEND
        if not await self.claim_coordinator.claim(event.event_hash):
            return LimitedTerminalState.REJECTED_BEFORE_SEND
        try:
            result = await self.controlled_sender.send_envelope(envelope)
        except PermissionError:
            return await self._terminalize_claimed_unknown(event.event_hash)
        terminal = (
            LimitedTerminalState.CONFIRMED
            if result is ControlledOutboundResult.CONFIRMED
            else LimitedTerminalState.UNKNOWN
        )
        try:
            self._write_receipt(event.event_hash, terminal)
        except (OSError, RuntimeError):
            return await self._terminalize_claimed_unknown(event.event_hash)
        if terminal is LimitedTerminalState.UNKNOWN:
            await self.claim_coordinator.terminalize_unknown(event.event_hash)
        return terminal

    async def _terminalize_claimed_unknown(
        self, event_hash: str
    ) -> LimitedTerminalState:
        """Drain after a claimed path cannot produce a trustworthy receipt.

        Args:
            event_hash: Claimed event that cannot be retried.

        Returns:
            The conservative terminal state.
        """

        try:
            self._write_receipt(event_hash, LimitedTerminalState.UNKNOWN)
        except (OSError, RuntimeError):
            pass
        await self.claim_coordinator.terminalize_unknown(event_hash)
        return LimitedTerminalState.UNKNOWN

    def _write_receipt(self, event_hash: str, terminal: LimitedTerminalState) -> None:
        """Exclusively create one redacted terminal receipt per event hash."""

        self.receipts_directory.mkdir(parents=True, exist_ok=True)
        path = self.receipts_directory / f"{event_hash}.json"
        payload = json.dumps(
            {
                "campaign_hash": self.campaign.contract.campaign_id_hash,
                "event_hash": event_hash,
                "terminal_state": terminal.value,
                "budget_consumed": True,
                "receipt_hash": hashlib.sha256(
                    f"{event_hash}:{terminal.value}".encode()
                ).hexdigest(),
            },
            sort_keys=True,
        )
        try:
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError as exc:
            raise RuntimeError("receipt conflict") from exc
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
