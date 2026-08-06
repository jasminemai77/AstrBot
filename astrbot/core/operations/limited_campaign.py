"""Offline-only Gate 5 limited-production campaign contract."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from enum import StrEnum

from .mode_controller import OperationalMode
from .safe_config_loader import compute_private_target_hash


class CampaignState(StrEnum):
    """Gate 5 campaign states without an activation side effect."""

    INACTIVE = "INACTIVE"
    ACTIVE = "ACTIVE"
    DRAINING = "DRAINING"
    TERMINAL = "TERMINAL"


@dataclass(frozen=True, slots=True)
class CampaignContract:
    """Redacted frozen contract for a future independently authorized campaign."""

    campaign_id_hash: str
    contract_hash: str
    target_hash: str
    total_budget: int = 3
    per_event_budget: int = 1
    retry_budget: int = 0
    timeout_seconds: int = 15

    def __post_init__(self) -> None:
        """Reject a contract that differs from the frozen Gate 5 values.

        Raises:
            ValueError: If a caller supplies an altered policy or a non-digest
                value for a redacted identity.
        """

        if (
            self.total_budget,
            self.per_event_budget,
            self.retry_budget,
            self.timeout_seconds,
        ) != (
            3,
            1,
            0,
            15,
        ):
            raise ValueError("Gate 5 campaign contract is frozen")
        for value in (self.campaign_id_hash, self.contract_hash, self.target_hash):
            if len(value) != 64 or any(
                character not in "0123456789abcdef" for character in value
            ):
                raise ValueError("campaign identities must be SHA-256 digests")

    @classmethod
    def freeze(
        cls, campaign_id: str, real_target_identifier: object
    ) -> CampaignContract:
        """Create a redacted offline contract without activating it.

        Args:
            campaign_id: Opaque new campaign identifier.
            real_target_identifier: Private numeric target held only at the hash boundary.

        Returns:
            A frozen inactive campaign contract.
        """

        campaign_hash = hashlib.sha256(campaign_id.encode()).hexdigest()
        target_hash = compute_private_target_hash(real_target_identifier)
        return cls(
            campaign_id_hash=campaign_hash,
            contract_hash=hashlib.sha256(
                f"{campaign_hash}:{target_hash}:3:1:0:15".encode()
            ).hexdigest(),
            target_hash=target_hash,
        )


@dataclass(slots=True)
class LimitedCampaignLedger:
    """Single in-memory authority used only by offline Gate 5 policy tests."""

    contract: CampaignContract
    state: CampaignState = CampaignState.INACTIVE
    budget_remaining: int = 3
    reserved_event_hashes: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        """Bind in-memory offline budget accounting to its frozen contract.

        Raises:
            ValueError: If construction would inject an impossible budget or
                non-redacted event record.
        """

        if not 0 <= self.budget_remaining <= self.contract.total_budget:
            raise ValueError("offline ledger budget exceeds frozen contract")
        if len(self.reserved_event_hashes) > self.contract.total_budget:
            raise ValueError("offline ledger has too many events")
        if self.budget_remaining != self.contract.total_budget - len(
            self.reserved_event_hashes
        ):
            raise ValueError("offline ledger budget does not match events")
        if any(
            len(value) != 64
            or any(character not in "0123456789abcdef" for character in value)
            for value in self.reserved_event_hashes
        ):
            raise ValueError("offline ledger event identities must be SHA-256 digests")

    def evaluate(
        self,
        *,
        mode: OperationalMode,
        target_hash: str,
        trigger_allowed: bool,
        platform_connected: bool,
        binding_current: bool,
        receipt_conflict: bool,
        duplicate_claim: bool,
        outcome: str | None = None,
    ) -> str:
        """Evaluate one future attempt without calling any platform boundary.

        Any safety fault drains the contract. The method intentionally never
        creates authorization, request, sender, or platform-call objects.
        """

        if outcome == "UNKNOWN" or duplicate_claim:
            self.state = CampaignState.DRAINING
            return "DRAINING"
        if self.state is not CampaignState.ACTIVE:
            return "REJECTED_BEFORE_SEND"
        if mode is not OperationalMode.LIMITED_PRODUCTION:
            return "REJECTED_BEFORE_SEND"
        if (
            target_hash != self.contract.target_hash
            or not trigger_allowed
            or not platform_connected
            or not binding_current
            or receipt_conflict
            or self.budget_remaining <= 0
        ):
            return "REJECTED_BEFORE_SEND"
        return "ELIGIBLE_OFFLINE_ONLY"

    def reserve_offline_event(self, event_id: str) -> str:
        """Reserve one simulated event without authorizing an outbound call.

        Args:
            event_id: Opaque unique event identifier for an offline test.

        Returns:
            The policy result. A duplicate reservation drains the campaign;
            exhausting its fixed total budget rejects before any send boundary.
        """

        if self.state is not CampaignState.ACTIVE or not event_id:
            return "REJECTED_BEFORE_SEND"
        event_hash = hashlib.sha256(event_id.encode()).hexdigest()
        if event_hash in self.reserved_event_hashes:
            self.state = CampaignState.DRAINING
            return "DRAINING"
        if self.budget_remaining <= 0:
            return "REJECTED_BEFORE_SEND"
        self.reserved_event_hashes.add(event_hash)
        self.budget_remaining -= 1
        return "RESERVED_OFFLINE_ONLY"
