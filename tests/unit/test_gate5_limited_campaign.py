"""Offline Gate 5 limited-production contract tests."""

import pytest

from astrbot.core.operations.limited_campaign import (
    CampaignContract,
    CampaignState,
    LimitedCampaignLedger,
)
from astrbot.core.operations.mode_controller import (
    OperationalMode,
    OperationalModeController,
)


def test_inactive_or_shadow_campaign_cannot_reach_a_platform_boundary() -> None:
    """Gate 5 remains inactive and SHADOW denies every candidate offline."""

    contract = CampaignContract.freeze("new-campaign", "1238565")
    ledger = LimitedCampaignLedger(contract)

    assert (
        ledger.evaluate(
            mode=OperationalMode.SHADOW,
            target_hash=contract.target_hash,
            trigger_allowed=True,
            platform_connected=True,
            binding_current=True,
            receipt_conflict=False,
            duplicate_claim=False,
        )
        == "REJECTED_BEFORE_SEND"
    )


def test_limited_contract_rejects_wrong_target_and_drains_unknown() -> None:
    """Wrong bindings reject before send and unknown delivery drains immediately."""

    contract = CampaignContract.freeze("new-campaign", "1238565")
    ledger = LimitedCampaignLedger(contract, CampaignState.ACTIVE)

    assert (
        ledger.evaluate(
            mode=OperationalMode.LIMITED_PRODUCTION,
            target_hash="wrong",
            trigger_allowed=True,
            platform_connected=True,
            binding_current=True,
            receipt_conflict=False,
            duplicate_claim=False,
        )
        == "REJECTED_BEFORE_SEND"
    )
    assert (
        ledger.evaluate(
            mode=OperationalMode.LIMITED_PRODUCTION,
            target_hash=contract.target_hash,
            trigger_allowed=True,
            platform_connected=True,
            binding_current=True,
            receipt_conflict=False,
            duplicate_claim=False,
            outcome="UNKNOWN",
        )
        == "DRAINING"
    )
    assert ledger.state is CampaignState.DRAINING


@pytest.mark.parametrize(
    ("trigger_allowed", "platform_connected", "binding_current", "receipt_conflict"),
    [
        (False, True, True, False),
        (True, False, True, False),
        (True, True, False, False),
        (True, True, True, True),
    ],
)
def test_pre_send_contract_faults_fail_closed(
    trigger_allowed: bool,
    platform_connected: bool,
    binding_current: bool,
    receipt_conflict: bool,
) -> None:
    """Every failed pre-send predicate denies before a platform boundary."""

    contract = CampaignContract.freeze("new-campaign", "1238565")
    ledger = LimitedCampaignLedger(contract, CampaignState.ACTIVE)

    assert (
        ledger.evaluate(
            mode=OperationalMode.LIMITED_PRODUCTION,
            target_hash=contract.target_hash,
            trigger_allowed=trigger_allowed,
            platform_connected=platform_connected,
            binding_current=binding_current,
            receipt_conflict=receipt_conflict,
            duplicate_claim=False,
        )
        == "REJECTED_BEFORE_SEND"
    )
    assert ledger.budget_remaining == 3


def test_total_and_single_event_budgets_are_bounded_offline() -> None:
    """Only three distinct offline events fit the frozen total budget."""

    contract = CampaignContract.freeze("new-campaign", "1238565")
    ledger = LimitedCampaignLedger(contract, CampaignState.ACTIVE)

    assert ledger.reserve_offline_event("event-1") == "RESERVED_OFFLINE_ONLY"
    assert ledger.reserve_offline_event("event-2") == "RESERVED_OFFLINE_ONLY"
    assert ledger.reserve_offline_event("event-3") == "RESERVED_OFFLINE_ONLY"
    assert ledger.budget_remaining == 0
    assert ledger.reserve_offline_event("event-4") == "REJECTED_BEFORE_SEND"
    assert ledger.reserve_offline_event("event-3") == "DRAINING"


@pytest.mark.parametrize(
    "field_name",
    ["total_budget", "per_event_budget", "retry_budget", "timeout_seconds"],
)
def test_direct_constructor_cannot_alter_the_frozen_contract(field_name: str) -> None:
    """Direct construction cannot bypass the 3/1/0/15 frozen policy."""

    frozen = CampaignContract.freeze("new-campaign", "1238565")
    values = {
        "campaign_id_hash": frozen.campaign_id_hash,
        "contract_hash": frozen.contract_hash,
        "target_hash": frozen.target_hash,
        "total_budget": frozen.total_budget,
        "per_event_budget": frozen.per_event_budget,
        "retry_budget": frozen.retry_budget,
        "timeout_seconds": frozen.timeout_seconds,
    }
    values[field_name] += 1

    with pytest.raises(ValueError, match="frozen"):
        CampaignContract(**values)


def test_offline_event_reservation_retains_only_a_digest() -> None:
    """An opaque event identifier is never retained as a ledger value."""

    contract = CampaignContract.freeze("new-campaign", "1238565")
    ledger = LimitedCampaignLedger(contract, CampaignState.ACTIVE)
    plaintext_event = "opaque-event-for-offline-policy"

    assert ledger.reserve_offline_event(plaintext_event) == "RESERVED_OFFLINE_ONLY"
    assert plaintext_event not in ledger.reserved_event_hashes
    assert all(len(value) == 64 for value in ledger.reserved_event_hashes)


def test_direct_ledger_constructor_cannot_inflate_campaign_budget() -> None:
    """Ledger construction cannot reserve more than the frozen total budget."""

    contract = CampaignContract.freeze("new-campaign", "1238565")

    with pytest.raises(ValueError, match="exceeds"):
        LimitedCampaignLedger(contract, CampaignState.ACTIVE, budget_remaining=99)


def test_production_mode_controller_cannot_enable_limited_production() -> None:
    """Gate 5 policy tests cannot turn the process into limited production."""

    controller = OperationalModeController()

    with pytest.raises(PermissionError):
        controller.transition(OperationalMode.LIMITED_PRODUCTION)
