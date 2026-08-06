"""Offline fake-platform tests for the Gate 5B controlled sender contract."""

from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from astrbot.core.core_lifecycle import AstrBotCoreLifecycle
from astrbot.core.operations.bounded_agent_response import (
    BoundedAgentResponseValidator,
    BoundedResponseInput,
)
from astrbot.core.operations.frozen_campaign_contract_authority import (
    ExpectedContractBinding,
    FrozenCampaignContractAuthority,
    FrozenCampaignContractAuthorityError,
)
from astrbot.core.operations.limited_campaign_activation_service import (
    LimitedCampaignActivationResult,
    LimitedCampaignActivationService,
)
from astrbot.core.operations.limited_campaign_runtime import (
    ExplicitWakeEvent,
    LimitedCampaignActivationCoordinator,
    LimitedCampaignClaimCoordinator,
    LimitedCampaignRuntimePath,
    LimitedCampaignState,
    LimitedTerminalState,
)
from astrbot.core.operations.mode_controller import (
    OperationalMode,
    OperationalModeController,
    OutboundDecision,
)
from astrbot.core.operations.safe_config_loader import compute_private_target_hash
from astrbot.core.platform.controlled_outbound_sender import (
    ControlledOutboundResult,
    ControlledOutboundSender,
    ValidatedOutboundEnvelopeFactory,
)
from astrbot.core.platform.platform import PlatformStatus


class _Mode:
    """Offline mode double that never changes an application runtime mode."""

    def __init__(self, allowed: bool, mode: OperationalMode) -> None:
        self.allowed = allowed
        self.mode = mode

    def authorize_outbound(self) -> OutboundDecision:
        """Return a fixed offline decision for fake-platform validation."""

        return OutboundDecision(self.allowed, "OFFLINE", self.mode)


_TEST_TARGET = "1238565"


class _Meta:
    """Minimal fake platform metadata."""

    id = "fake-platform"
    name = "aiocqhttp"


class _Platform:
    """Fake platform that records only call count and can fail after boundary."""

    def __init__(self, fail: bool = False) -> None:
        self.calls = 0
        self.fail = fail
        self.status = PlatformStatus.RUNNING

    def meta(self) -> _Meta:
        """Return fake metadata without an adapter or network connection."""

        return _Meta()

    async def send_by_session(self, _session: object, _message: object) -> None:
        """Record one fake platform call and optionally make its result unknown."""

        self.calls += 1
        if self.fail:
            raise TimeoutError


class _Manager:
    """Fake manager that owns exactly one connected fake platform."""

    def __init__(self, platform: _Platform) -> None:
        self.platform = platform
        self.resolve_calls = 0
        self.connected = True

    def get_insts(self) -> list[_Platform]:
        """Return only the fake platform that this manager owns."""

        return [self.platform]

    def gate3d_connected_aiocqhttp(self) -> _Platform | None:
        """Return the unique fake connected platform without side effects."""

        return self.platform if self.connected else None

    def resolve_controlled_outbound_sender(
        self, platform: _Platform, **kwargs
    ) -> ControlledOutboundSender | None:
        """Compose the production sender shape for lifecycle-only tests."""

        self.resolve_calls += 1
        if platform is not self.platform:
            return None
        return ControlledOutboundSender(self, platform, **kwargs)


def _authority() -> FrozenCampaignContractAuthority:
    """Build an isolated authority with the production target-hash semantics."""

    return FrozenCampaignContractAuthority(
        ExpectedContractBinding(
            campaign_hash="c" * 64,
            contract_hash="d" * 64,
            target_hash=compute_private_target_hash(_TEST_TARGET),
            target_hash_algorithm="SHA-256",
            target_normalization_version="NUMERIC_DECIMAL_V1",
            response_constraints_hash="e" * 64,
            trigger_mode="EXPLICIT_USER_WAKE_FROM_WHITELIST",
            response_mode="BOUNDED_AGENT_RESPONSE",
            total_budget=3,
            per_event_budget=1,
            retry_budget=0,
            timeout_seconds=15,
            stop_conditions_hash="f" * 64,
            restart_policy_hash="a" * 64,
            rollback_policy_hash="b" * 64,
        ),
        authority_fingerprint="1" * 64,
    )


def _response_input(
    authority: FrozenCampaignContractAuthority | None = None,
) -> BoundedResponseInput:
    """Return one valid current-event response binding for offline tests."""

    authority = authority or _authority()
    return BoundedResponseInput(
        explicit_current_wake=True,
        event_already_sent=False,
        response_generated_for_current_event=True,
        response_is_background=False,
        target=_TEST_TARGET,
        event_hash="e" * 64,
        observed_campaign_hash=authority.expected_campaign_hash,
        observed_contract_hash=authority.expected_contract_hash,
        observed_target_hash=authority.expected_target_hash,
        observed_response_constraints_hash=(
            authority.expected_response_constraints_hash
        ),
        observed_trigger_mode=authority.expected_trigger_mode,
        observed_response_mode=authority.expected_response_mode,
        runtime_instance_hash="r" * 64,
        platform_binding_hash="p" * 64,
        sender_binding_hash="s" * 64,
    )


def _validator(
    authority: FrozenCampaignContractAuthority,
) -> BoundedAgentResponseValidator:
    """Build a validator using owned fake runtime facts, not caller booleans."""

    return BoundedAgentResponseValidator(
        authority,
        campaign_active_supplier=lambda: True,
        mode_controller=_Mode(True, OperationalMode.LIMITED_PRODUCTION),
        platform_binding_current_supplier=lambda: True,
    )


def _controlled_sender(
    platform: _Platform,
    mode: _Mode,
    manager: _Manager | None = None,
    authority: FrozenCampaignContractAuthority | None = None,
) -> ControlledOutboundSender:
    """Build a sender bound to the fake current runtime values."""

    authority = authority or _authority()
    return ControlledOutboundSender(
        manager or _Manager(platform),
        platform,
        runtime_instance_hash_supplier=lambda: "r" * 64,
        platform_binding_hash_supplier=lambda: "p" * 64,
        sender_binding_hash_supplier=lambda: "s" * 64,
        mode_controller=mode,
        authority=authority,
        campaign_active_supplier=lambda: True,
    )


async def _activate_campaign_for_test(
    campaign: LimitedCampaignActivationCoordinator,
    authority: FrozenCampaignContractAuthority,
) -> OperationalModeController:
    """Activate a fake-only campaign through the production service boundary."""

    mode = OperationalModeController()
    service = LimitedCampaignActivationService(
        authority,
        campaign,
        mode,
        platform_binding_current_supplier=lambda: True,
        platform_connected_supplier=lambda: True,
        sender_binding_current_supplier=lambda: True,
        target_binding_current_supplier=lambda: True,
        runtime_instance_current_supplier=lambda: True,
        response_provider_ready_supplier=lambda: True,
    )
    assert (
        await service.activate(service._activation_capability)
        is LimitedCampaignActivationResult.ACTIVATION_COMMITTED
    )
    return mode


@pytest.mark.asyncio
async def test_only_validated_envelope_reaches_fake_platform_once() -> None:
    """A validated Gate 5 response is single-use at the sole platform boundary."""

    authority = _authority()
    response = _validator(authority).validate(
        "one response", _response_input(authority)
    )
    assert response is not None
    envelope = ValidatedOutboundEnvelopeFactory.gate5_response(response, authority)
    platform = _Platform()
    sender = _controlled_sender(
        platform, _Mode(True, OperationalMode.LIMITED_PRODUCTION), authority=authority
    )

    assert await sender.send_envelope(envelope) is ControlledOutboundResult.CONFIRMED
    with pytest.raises(PermissionError):
        await sender.send_envelope(envelope)
    assert platform.calls == 1


@pytest.mark.asyncio
async def test_shadow_or_invalid_response_cannot_reach_fake_platform() -> None:
    """SHADOW and an empty response both fail before the fake send boundary."""

    authority = _authority()
    validator = _validator(authority)
    assert validator.validate("   ", _response_input(authority)) is None
    response = validator.validate("one response", _response_input(authority))
    assert response is not None
    platform = _Platform()
    sender = _controlled_sender(
        platform, _Mode(False, OperationalMode.SHADOW), authority=authority
    )

    with pytest.raises(PermissionError):
        await sender.send_envelope(
            ValidatedOutboundEnvelopeFactory.gate5_response(response, authority)
        )
    assert platform.calls == 0


@pytest.mark.asyncio
async def test_claim_budget_unknown_and_restart_are_fail_closed(tmp_path: Path) -> None:
    """Unknown delivery drains, consumes budget once, and restart becomes inactive."""

    authority = _authority()
    contract = authority.campaign_contract()
    campaign = LimitedCampaignActivationCoordinator(authority, tmp_path / "state.json")
    await _activate_campaign_for_test(campaign, authority)
    claim = LimitedCampaignClaimCoordinator(campaign)
    platform = _Platform(fail=True)
    sender = _controlled_sender(
        platform, _Mode(True, OperationalMode.LIMITED_PRODUCTION), authority=authority
    )
    runtime = LimitedCampaignRuntimePath(
        campaign,
        claim,
        sender,
        tmp_path / "receipts",
        authority,
        _Mode(True, OperationalMode.LIMITED_PRODUCTION),
        lambda: True,
    )
    event = ExplicitWakeEvent("e" * 64, contract.target_hash, True, True, True)
    assert (
        await runtime.execute(event, "one response", _response_input(authority))
        is LimitedTerminalState.UNKNOWN
    )
    assert campaign.state is LimitedCampaignState.DRAINING
    assert campaign.budget_remaining == 2
    assert platform.calls == 1
    await campaign.recover_on_startup()
    assert campaign.state is LimitedCampaignState.INACTIVE


@pytest.mark.asyncio
async def test_duplicate_event_drains_without_second_fake_platform_call(
    tmp_path: Path,
) -> None:
    """A duplicate event is denied and drains before another platform boundary."""

    authority = _authority()
    campaign = LimitedCampaignActivationCoordinator(authority, tmp_path / "state.json")
    await _activate_campaign_for_test(campaign, authority)
    claim = LimitedCampaignClaimCoordinator(campaign)
    event_hash = "d" * 64

    assert await claim.claim(event_hash)
    assert not await claim.claim(event_hash)
    assert campaign.state is LimitedCampaignState.DRAINING
    assert campaign.budget_remaining == 2
    await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_mutated_envelope_binding_fails_before_fake_platform() -> None:
    """Final boundary rechecks even an illicit post-validation payload mutation."""

    authority = _authority()
    response = _validator(authority).validate(
        "one response", _response_input(authority)
    )
    assert response is not None
    envelope = ValidatedOutboundEnvelopeFactory.gate5_response(response, authority)
    object.__setattr__(envelope, "_response", "altered response")
    platform = _Platform()
    sender = _controlled_sender(
        platform, _Mode(True, OperationalMode.LIMITED_PRODUCTION), authority=authority
    )

    with pytest.raises(PermissionError):
        await sender.send_envelope(envelope)
    assert platform.calls == 0


@pytest.mark.asyncio
async def test_disconnect_after_preclaim_becomes_unknown_without_fake_send(
    tmp_path: Path,
) -> None:
    """A current-platform loss after claim drains without reaching the boundary."""

    authority = _authority()
    contract = authority.campaign_contract()
    campaign = LimitedCampaignActivationCoordinator(authority, tmp_path / "state.json")
    await _activate_campaign_for_test(campaign, authority)
    platform = _Platform()
    manager = _Manager(platform)
    sender = _controlled_sender(
        platform,
        _Mode(True, OperationalMode.LIMITED_PRODUCTION),
        manager,
        authority,
    )
    claim = LimitedCampaignClaimCoordinator(campaign)
    runtime = LimitedCampaignRuntimePath(
        campaign,
        claim,
        sender,
        tmp_path / "receipts",
        authority,
        _Mode(True, OperationalMode.LIMITED_PRODUCTION),
        lambda: True,
    )
    event = ExplicitWakeEvent("e" * 64, contract.target_hash, True, True, True)
    original_claim = claim.claim

    async def claim_then_disconnect(event_hash: str) -> bool:
        """Lose the current OneBot binding only after the pre-claim check."""

        claimed = await original_claim(event_hash)
        manager.connected = False
        return claimed

    claim.claim = claim_then_disconnect  # type: ignore[method-assign]
    assert (
        await runtime.execute(event, "one response", _response_input(authority))
        is LimitedTerminalState.UNKNOWN
    )
    assert campaign.state is LimitedCampaignState.DRAINING
    assert campaign.budget_remaining == 2
    assert platform.calls == 0


@pytest.mark.asyncio
async def test_production_lifecycle_composes_inactive_runtime_from_resolver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Production lifecycle composes the path without arming or sending it."""

    monkeypatch.setenv("ASTRBOT_GATE5B_COMPOSITION_ENABLED", "1")
    platform = _Platform()
    manager = _Manager(platform)
    lifecycle = AstrBotCoreLifecycle.__new__(AstrBotCoreLifecycle)
    lifecycle.gate3d_binding_lock = asyncio.Lock()
    lifecycle.platform_manager = manager
    lifecycle.limited_campaign_contract_authority = None
    lifecycle.limited_campaign_runtime_path = None
    lifecycle.limited_campaign_controlled_sender = None
    lifecycle.limited_campaign_activation_coordinator = None
    lifecycle.provider_manager = SimpleNamespace(curr_provider_inst=object())
    lifecycle.pipeline_scheduler_mapping = {}
    assert await lifecycle._compose_gate5b_limited_campaign_runtime(
        state_path=tmp_path / "state.json",
        receipts_directory=tmp_path / "receipts",
        runtime_instance_hash_supplier=lambda: "r" * 64,
        platform_binding_hash_supplier=lambda: "p" * 64,
        sender_binding_hash_supplier=lambda: "s" * 64,
    )
    assert manager.resolve_calls == 1
    assert lifecycle.limited_campaign_runtime_path is not None
    assert lifecycle.limited_campaign_activation_coordinator is not None
    assert lifecycle.limited_campaign_contract_authority is not None
    assert (
        lifecycle.limited_campaign_runtime_path.authority
        is lifecycle.limited_campaign_contract_authority
    )
    assert (
        lifecycle.limited_campaign_controlled_sender._authority
        is lifecycle.limited_campaign_contract_authority
    )
    assert (
        lifecycle.limited_campaign_activation_coordinator.state
        is LimitedCampaignState.INACTIVE
    )
    assert lifecycle.bounded_agent_response_provider is not None
    assert lifecycle.bounded_agent_response_provider.ready
    response_provider = lifecycle.bounded_agent_response_provider
    assert await lifecycle._compose_gate5b_limited_campaign_runtime(
        state_path=tmp_path / "state.json",
        receipts_directory=tmp_path / "receipts",
        runtime_instance_hash_supplier=lambda: "r" * 64,
        platform_binding_hash_supplier=lambda: "p" * 64,
        sender_binding_hash_supplier=lambda: "s" * 64,
    )
    assert lifecycle.bounded_agent_response_provider is response_provider
    assert manager.resolve_calls == 1
    assert platform.calls == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [None, "0", "false", "invalid", "2"])
async def test_production_lifecycle_gate5b_composition_is_disabled_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    """Missing, false, and malformed controls register no Gate 5B component."""

    if value is None:
        monkeypatch.delenv("ASTRBOT_GATE5B_COMPOSITION_ENABLED", raising=False)
    else:
        monkeypatch.setenv("ASTRBOT_GATE5B_COMPOSITION_ENABLED", value)
    platform = _Platform()
    manager = _Manager(platform)
    lifecycle = AstrBotCoreLifecycle.__new__(AstrBotCoreLifecycle)
    lifecycle.gate3d_binding_lock = asyncio.Lock()
    lifecycle.platform_manager = manager
    lifecycle.limited_campaign_contract_authority = None
    lifecycle.limited_campaign_runtime_path = None
    lifecycle.limited_campaign_controlled_sender = None
    lifecycle.limited_campaign_activation_coordinator = None
    lifecycle.limited_campaign_activation_service = None
    lifecycle.explicit_whitelist_wake_ingress = None
    lifecycle.bounded_agent_response_provider = None
    lifecycle.pipeline_scheduler_mapping = {}

    assert not await lifecycle._compose_gate5b_limited_campaign_runtime(
        state_path=tmp_path / "state.json",
        receipts_directory=tmp_path / "receipts",
        runtime_instance_hash_supplier=lambda: "r" * 64,
        platform_binding_hash_supplier=lambda: "p" * 64,
        sender_binding_hash_supplier=lambda: "s" * 64,
    )
    assert manager.resolve_calls == 0
    assert lifecycle.limited_campaign_contract_authority is None
    assert lifecycle.limited_campaign_runtime_path is None
    assert lifecycle.limited_campaign_controlled_sender is None
    assert lifecycle.limited_campaign_activation_coordinator is None
    assert lifecycle.limited_campaign_activation_service is None
    assert lifecycle.explicit_whitelist_wake_ingress is None
    assert lifecycle.bounded_agent_response_provider is None
    assert platform.calls == 0


@pytest.mark.asyncio
async def test_lifecycle_binding_clear_drains_active_campaign_and_detaches_ingress(
    tmp_path: Path,
) -> None:
    """A platform revocation clears the one owned Gate 5B composition."""

    authority = _authority()
    campaign = LimitedCampaignActivationCoordinator(authority, tmp_path / "state.json")
    mode = OperationalModeController()
    service = LimitedCampaignActivationService(
        authority,
        campaign,
        mode,
        platform_binding_current_supplier=lambda: True,
        platform_connected_supplier=lambda: True,
        sender_binding_current_supplier=lambda: True,
        target_binding_current_supplier=lambda: True,
        runtime_instance_current_supplier=lambda: True,
        response_provider_ready_supplier=lambda: True,
    )
    assert (
        await service.activate(service._activation_capability)
        is LimitedCampaignActivationResult.ACTIVATION_COMMITTED
    )
    lifecycle = AstrBotCoreLifecycle.__new__(AstrBotCoreLifecycle)
    lifecycle.gate3d_binding_lock = asyncio.Lock()
    lifecycle.pipeline_scheduler_mapping = {}
    lifecycle.limited_campaign_activation_service = service
    lifecycle.limited_campaign_activation_coordinator = campaign
    lifecycle.explicit_whitelist_wake_ingress = object()
    lifecycle.bounded_agent_response_provider = object()
    lifecycle.limited_campaign_runtime_path = object()
    lifecycle.limited_campaign_controlled_sender = object()
    lifecycle.limited_campaign_contract_authority = authority

    await lifecycle._clear_gate5b_limited_campaign_runtime()

    assert campaign.state is LimitedCampaignState.DRAINING
    assert mode.mode is OperationalMode.SHADOW
    assert lifecycle.explicit_whitelist_wake_ingress is None
    assert lifecycle.bounded_agent_response_provider is None
    assert lifecycle.limited_campaign_activation_service is None
    assert lifecycle.limited_campaign_runtime_path is None


def test_validator_rejects_observed_contract_or_target_mismatch() -> None:
    """Caller-controlled facts cannot override the frozen authority binding."""

    authority = _authority()
    validator = _validator(authority)
    invalid_contract = _response_input(authority)
    object.__setattr__(invalid_contract, "observed_contract_hash", "0" * 64)
    assert validator.validate("one response", invalid_contract) is None
    invalid_target = _response_input(authority)
    object.__setattr__(invalid_target, "observed_target_hash", "0" * 64)
    assert validator.validate("one response", invalid_target) is None


def test_manifest_missing_corrupt_or_mismatched_fails_closed(tmp_path: Path) -> None:
    """Authority loading rejects unavailable, malformed, and changed manifests."""

    missing = tmp_path / "missing.json"
    with pytest.raises(FrozenCampaignContractAuthorityError):
        FrozenCampaignContractAuthority.load_for_test(missing, "0" * 64)
    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{", encoding="utf-8")
    with pytest.raises(FrozenCampaignContractAuthorityError):
        FrozenCampaignContractAuthority.load_for_test(corrupt, "0" * 64)
    production_manifest = Path(
        ".agents/GATE_5B_LIMITED_PRODUCTION_AUTHORIZATION_MANIFEST.json"
    )
    payload = json.loads(production_manifest.read_text(encoding="utf-8"))
    payload["authorization_manifest_hash"] = "0" * 64
    changed = tmp_path / "changed.json"
    changed.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(FrozenCampaignContractAuthorityError):
        FrozenCampaignContractAuthority.load_for_test(
            changed, payload["authorization_packet_hash"]
        )


def test_production_authority_uses_regenerated_private_target_semantics() -> None:
    """Production authority rejects the superseded alias-target contract shape."""

    authority = FrozenCampaignContractAuthority.load_production()

    assert authority.expected_target_hash_algorithm == "SHA-256"
    assert authority.expected_target_normalization_version == "NUMERIC_DECIMAL_V1"
    assert (
        authority.expected_target_hash
        != hashlib.sha256(b"limited_target_01").hexdigest()
    )
    assert not authority.matches(
        authority_fingerprint="0" * 64,
        campaign_hash="d64026781c2d9cc371868fc49f9f2b51e249e3a31cadea437ce2c904ad013c1b",
        contract_hash="03937ba2228b088decf9d3c9e05b2ea2213e6d85bb5c0842f6ec1e891669df3c",
        target_hash="d7d341381c0cf52f602f632c4d26dce752ea43ab6d1d9ae2376b4072bdb43bd7",
        response_constraints_hash=authority.expected_response_constraints_hash,
    )


@pytest.mark.asyncio
async def test_other_authority_envelope_cannot_reach_fake_platform() -> None:
    """A sender accepts only envelopes tied to its own authority fingerprint."""

    authority = _authority()
    other_authority = replace(authority, authority_fingerprint="0" * 64)
    response = _validator(authority).validate(
        "one response", _response_input(authority)
    )
    assert response is not None
    envelope = ValidatedOutboundEnvelopeFactory.gate5_response(response, authority)
    platform = _Platform()
    sender = _controlled_sender(
        platform,
        _Mode(True, OperationalMode.LIMITED_PRODUCTION),
        authority=other_authority,
    )

    with pytest.raises(PermissionError):
        await sender.send_envelope(envelope)
    assert platform.calls == 0


@pytest.mark.asyncio
async def test_claimed_receipt_conflict_drains_without_retry(tmp_path: Path) -> None:
    """A receipt conflict after claim terminalizes conservatively and drains."""

    authority = _authority()
    contract = authority.campaign_contract()
    campaign = LimitedCampaignActivationCoordinator(authority, tmp_path / "state.json")
    await _activate_campaign_for_test(campaign, authority)
    platform = _Platform()
    sender = _controlled_sender(
        platform, _Mode(True, OperationalMode.LIMITED_PRODUCTION), authority=authority
    )
    runtime = LimitedCampaignRuntimePath(
        campaign,
        LimitedCampaignClaimCoordinator(campaign),
        sender,
        tmp_path / "receipts",
        authority,
        _Mode(True, OperationalMode.LIMITED_PRODUCTION),
        lambda: True,
    )
    event = ExplicitWakeEvent("f" * 64, contract.target_hash, True, True, True)
    runtime._write_receipt = lambda *_args: (_ for _ in ()).throw(  # type: ignore[method-assign]
        RuntimeError("receipt conflict")
    )

    assert (
        await runtime.execute(event, "one response", _response_input(authority))
        is LimitedTerminalState.UNKNOWN
    )
    assert campaign.state is LimitedCampaignState.DRAINING
    assert campaign.budget_remaining == 2
    assert platform.calls == 1
