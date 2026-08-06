"""Offline tests for the Gate 5B activation and live wake entrypoints."""

from __future__ import annotations

from time import time
from types import SimpleNamespace

import pytest

from astrbot.core.operations.bounded_agent_response_provider import (
    BoundedAgentResponseProvider,
)
from astrbot.core.operations.explicit_whitelist_wake_ingress import (
    ExplicitWhitelistWakeIngress,
    ExplicitWhitelistWakeResult,
)
from astrbot.core.operations.frozen_campaign_contract_authority import (
    ExpectedContractBinding,
    FrozenCampaignContractAuthority,
)
from astrbot.core.operations.limited_campaign_activation_service import (
    LimitedCampaignActivationResult,
    LimitedCampaignActivationService,
)
from astrbot.core.operations.limited_campaign_runtime import (
    LimitedCampaignActivationCoordinator,
    LimitedCampaignState,
)
from astrbot.core.operations.mode_controller import (
    OperationalMode,
    OperationalModeController,
)
from astrbot.core.operations.safe_config_loader import compute_private_target_hash

_TEST_TARGET = "1238565"


class _Meta:
    """Fake connected platform metadata."""

    id = "fake-platform"
    name = "aiocqhttp"


class _Platform:
    """Fake production-platform shape without a send implementation."""

    def meta(self) -> _Meta:
        """Return fixed fake metadata."""

        return _Meta()


class _Event:
    """Fake EventBus event with only the ingress-required surface."""

    def __init__(self, target: str, message_id: str = "message-1") -> None:
        self.created_at = time()
        self.message_obj = SimpleNamespace(message_id=message_id)
        self._target = target
        self.stopped = False
        self.is_at_or_wake_command = True
        self.is_wake = True
        self.message_str = "current live request"
        self.unified_msg_origin = "fake:group:limited-target"

    def get_platform_name(self) -> str:
        """Return the frozen platform type."""

        return "aiocqhttp"

    def get_platform_id(self) -> str:
        """Return the fake connected platform identity."""

        return "fake-platform"

    def get_group_id(self) -> str:
        """Return the fake target only inside offline test memory."""

        return self._target

    def stop_event(self) -> None:
        """Record that the ordinary pipeline cannot make a second reply."""

        self.stopped = True


class _RuntimePath:
    """Fake owned Runtime Path that records ingress forwarding only."""

    def __init__(
        self,
        campaign: LimitedCampaignActivationCoordinator,
        mode_controller: OperationalModeController,
    ) -> None:
        self.campaign = campaign
        self.mode_controller = mode_controller
        self.platform_binding_current_supplier = lambda: True
        self.calls = 0

    async def execute(self, *_args) -> None:
        """Record one forwarding call without a sender or platform boundary."""

        self.calls += 1


class _Provider:
    """Fake candidate-only chat provider without a platform boundary."""

    def __init__(self, response: str = "offline response") -> None:
        self.response = response
        self.calls = 0

    async def text_chat(self, **_kwargs):
        """Return one fake completion without delivering it."""

        self.calls += 1
        return SimpleNamespace(completion_text=self.response)


class _FailingProvider(_Provider):
    """Fake generator failure without a delivery boundary."""

    async def text_chat(self, **_kwargs):
        """Raise a controlled provider failure."""

        self.calls += 1
        raise RuntimeError("offline provider failure")


def _authority() -> FrozenCampaignContractAuthority:
    """Build a fixture authority with production target-hash semantics."""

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


def _response_provider(
    authority: FrozenCampaignContractAuthority,
    response: str = "offline response",
) -> tuple[BoundedAgentResponseProvider, _Provider]:
    """Build one lifecycle-shaped in-memory candidate provider."""

    provider = _Provider(response)
    return (
        BoundedAgentResponseProvider(
            authority,
            provider_supplier=lambda: provider,
            runtime_instance_hash_supplier=lambda: "r" * 64,
        ),
        provider,
    )


def _service(
    campaign: LimitedCampaignActivationCoordinator,
    authority: FrozenCampaignContractAuthority,
    *,
    platform_current: bool = True,
    target_current: bool = True,
    provider_ready: bool = True,
) -> tuple[LimitedCampaignActivationService, OperationalModeController]:
    """Build one fake-only service from lifecycle-owned supplier shapes."""

    mode = OperationalModeController()
    return (
        LimitedCampaignActivationService(
            authority,
            campaign,
            mode,
            platform_binding_current_supplier=lambda: platform_current,
            platform_connected_supplier=lambda: platform_current,
            sender_binding_current_supplier=lambda: platform_current,
            target_binding_current_supplier=lambda: target_current,
            runtime_instance_current_supplier=lambda: platform_current,
            response_provider_ready_supplier=lambda: provider_ready,
        ),
        mode,
    )


@pytest.mark.asyncio
async def test_activation_defaults_disabled_and_rejects_caller_capability(
    tmp_path,
) -> None:
    """The entry exists but arbitrary caller authorization cannot activate it."""

    authority = _authority()
    campaign = LimitedCampaignActivationCoordinator(authority, tmp_path / "state.json")
    service, mode = _service(campaign, authority)

    assert service.entry_available
    assert not service.activation_authorized
    assert campaign.state is LimitedCampaignState.INACTIVE
    assert mode.mode is OperationalMode.SHADOW
    assert (
        await service.activate(object())
        is LimitedCampaignActivationResult.ACTIVATION_REJECTED_AUTHORIZATION
    )
    assert campaign.state is LimitedCampaignState.INACTIVE
    assert mode.mode is OperationalMode.SHADOW


@pytest.mark.asyncio
async def test_platform_or_target_binding_rejects_before_activation(tmp_path) -> None:
    """Live platform and target facts are independently required at activation."""

    authority = _authority()
    platform_campaign = LimitedCampaignActivationCoordinator(
        authority, tmp_path / "platform.json"
    )
    service, mode = _service(platform_campaign, authority, platform_current=False)
    assert (
        await service.activate(service._activation_capability)
        is LimitedCampaignActivationResult.ACTIVATION_REJECTED_PLATFORM_NOT_CURRENT
    )
    assert platform_campaign.state is LimitedCampaignState.INACTIVE
    assert mode.mode is OperationalMode.SHADOW

    target_campaign = LimitedCampaignActivationCoordinator(
        authority, tmp_path / "target.json"
    )
    service, mode = _service(target_campaign, authority, target_current=False)
    assert (
        await service.activate(service._activation_capability)
        is LimitedCampaignActivationResult.ACTIVATION_REJECTED_PRECONDITION
    )
    assert target_campaign.state is LimitedCampaignState.INACTIVE
    assert mode.mode is OperationalMode.SHADOW


@pytest.mark.asyncio
async def test_activation_write_failure_restores_shadow_and_inactive(tmp_path) -> None:
    """A persistence failure cannot leave a partial active mode or Campaign."""

    authority = _authority()
    campaign = LimitedCampaignActivationCoordinator(authority, tmp_path / "state.json")
    service, mode = _service(campaign, authority)
    campaign._write_state = lambda: (_ for _ in ()).throw(OSError("offline"))

    assert (
        await service.activate(service._activation_capability)
        is LimitedCampaignActivationResult.ACTIVATION_REJECTED_PRECONDITION
    )
    assert campaign.state is LimitedCampaignState.INACTIVE
    assert mode.mode is OperationalMode.SHADOW


@pytest.mark.asyncio
async def test_inactive_or_shadow_wake_does_not_change_ordinary_pipeline(
    tmp_path,
) -> None:
    """An inactive Campaign rejects live events without touching the event."""

    authority = _authority()
    campaign = LimitedCampaignActivationCoordinator(authority, tmp_path / "state.json")
    service, mode = _service(campaign, authority)
    runtime = _RuntimePath(campaign, mode)
    ingress = ExplicitWhitelistWakeIngress(
        authority,
        service,
        runtime,
        platform_supplier=_Platform,
        runtime_instance_hash_supplier=lambda: "r" * 64,
        platform_binding_hash_supplier=lambda: "p" * 64,
        sender_binding_hash_supplier=lambda: "s" * 64,
        target_supplier=lambda: _TEST_TARGET,
        response_provider=None,
    )
    event = _Event(_TEST_TARGET)

    assert (
        await ingress.ingest(event)
        is ExplicitWhitelistWakeResult.REJECTED_CAMPAIGN_INACTIVE
    )
    assert not event.stopped
    assert runtime.calls == 0


@pytest.mark.asyncio
async def test_live_whitelist_event_forwards_once_without_sender_or_platform(
    tmp_path,
) -> None:
    """Only a current matching fake event reaches the owned fake Runtime Path."""

    authority = _authority()
    campaign = LimitedCampaignActivationCoordinator(authority, tmp_path / "state.json")
    service, mode = _service(campaign, authority)
    assert (
        await service.activate(service._activation_capability)
        is LimitedCampaignActivationResult.ACTIVATION_COMMITTED
    )
    runtime = _RuntimePath(campaign, mode)

    response_provider, provider = _response_provider(authority)

    ingress = ExplicitWhitelistWakeIngress(
        authority,
        service,
        runtime,
        platform_supplier=_Platform,
        runtime_instance_hash_supplier=lambda: "r" * 64,
        platform_binding_hash_supplier=lambda: "p" * 64,
        sender_binding_hash_supplier=lambda: "s" * 64,
        target_supplier=lambda: _TEST_TARGET,
        response_provider=response_provider,
    )
    event = _Event(_TEST_TARGET)

    assert await ingress.ingest(event) is ExplicitWhitelistWakeResult.FORWARDED
    assert event.stopped
    assert runtime.calls == 1
    assert provider.calls == 1
    assert await ingress.ingest(event) is ExplicitWhitelistWakeResult.REJECTED_REPLAY
    assert campaign.state is LimitedCampaignState.DRAINING
    assert mode.mode is OperationalMode.SHADOW
    assert runtime.calls == 1


@pytest.mark.asyncio
async def test_ingress_requires_pipeline_derived_wake_and_stable_message_identity(
    tmp_path,
) -> None:
    """Caller-created events cannot forge a wake or bypass replay detection."""

    authority = _authority()
    campaign = LimitedCampaignActivationCoordinator(authority, tmp_path / "state.json")
    service, mode = _service(campaign, authority)
    assert (
        await service.activate(service._activation_capability)
        is LimitedCampaignActivationResult.ACTIVATION_COMMITTED
    )
    runtime = _RuntimePath(campaign, mode)

    response_provider, provider = _response_provider(authority)

    ingress = ExplicitWhitelistWakeIngress(
        authority,
        service,
        runtime,
        platform_supplier=_Platform,
        runtime_instance_hash_supplier=lambda: "r" * 64,
        platform_binding_hash_supplier=lambda: "p" * 64,
        sender_binding_hash_supplier=lambda: "s" * 64,
        target_supplier=lambda: _TEST_TARGET,
        response_provider=response_provider,
    )
    not_a_wake = _Event(_TEST_TARGET, "message-2")
    not_a_wake.is_wake = False
    assert (
        await ingress.ingest(not_a_wake)
        is ExplicitWhitelistWakeResult.REJECTED_EVENT_NOT_CURRENT
    )
    assert runtime.calls == 0

    current = _Event(_TEST_TARGET, "message-3")
    assert await ingress.ingest(current) is ExplicitWhitelistWakeResult.FORWARDED
    recreated_replay = _Event(_TEST_TARGET, "message-3")
    assert (
        await ingress.ingest(recreated_replay)
        is ExplicitWhitelistWakeResult.REJECTED_REPLAY
    )
    assert campaign.state is LimitedCampaignState.DRAINING
    assert runtime.calls == 1
    assert provider.calls == 1


@pytest.mark.asyncio
async def test_noncurrent_or_wrong_target_event_never_reaches_runtime(tmp_path) -> None:
    """Historical and wrong-target events fail before an ingress forwarding call."""

    authority = _authority()
    campaign = LimitedCampaignActivationCoordinator(authority, tmp_path / "state.json")
    service, mode = _service(campaign, authority)
    assert (
        await service.activate(service._activation_capability)
        is LimitedCampaignActivationResult.ACTIVATION_COMMITTED
    )
    runtime = _RuntimePath(campaign, mode)
    ingress = ExplicitWhitelistWakeIngress(
        authority,
        service,
        runtime,
        platform_supplier=_Platform,
        runtime_instance_hash_supplier=lambda: "r" * 64,
        platform_binding_hash_supplier=lambda: "p" * 64,
        sender_binding_hash_supplier=lambda: "s" * 64,
        target_supplier=lambda: _TEST_TARGET,
    )
    historical = _Event(_TEST_TARGET)
    historical.created_at -= 31
    assert (
        await ingress.ingest(historical)
        is ExplicitWhitelistWakeResult.REJECTED_EVENT_NOT_CURRENT
    )
    assert (
        await ingress.ingest(_Event("wrong-target"))
        is ExplicitWhitelistWakeResult.REJECTED_TARGET
    )
    assert runtime.calls == 0


@pytest.mark.asyncio
async def test_unready_provider_rejects_activation_before_campaign_claim(
    tmp_path,
) -> None:
    """A missing or stale candidate provider cannot activate a campaign."""

    authority = _authority()
    campaign = LimitedCampaignActivationCoordinator(authority, tmp_path / "state.json")
    service, mode = _service(campaign, authority, provider_ready=False)

    assert (
        await service.activate(service._activation_capability)
        is LimitedCampaignActivationResult.ACTIVATION_REJECTED_RESPONSE_PROVIDER_NOT_READY
    )
    assert campaign.state is LimitedCampaignState.INACTIVE
    assert mode.mode is OperationalMode.SHADOW


@pytest.mark.asyncio
async def test_provider_rejects_empty_exception_and_second_generation(tmp_path) -> None:
    """Candidate failures and re-entry never create a sender or a retry."""

    authority = _authority()
    provider, fake_provider = _response_provider(authority, "")
    event = _Event(_TEST_TARGET, "message-provider")
    event_hash = "e" * 64

    assert await provider.generate_candidate(event, event_hash) is None
    assert await provider.generate_candidate(event, event_hash) is None
    assert fake_provider.calls == 1

    failing = _FailingProvider()
    exceptional = BoundedAgentResponseProvider(
        authority,
        provider_supplier=lambda: failing,
        runtime_instance_hash_supplier=lambda: "r" * 64,
    )
    assert await exceptional.generate_candidate(_Event(_TEST_TARGET), "f" * 64) is None
    assert failing.calls == 1


@pytest.mark.asyncio
async def test_provider_binds_one_candidate_to_current_non_background_event() -> None:
    """Provider accepts one current event and refuses reuse or background work."""

    authority = _authority()
    provider, fake_provider = _response_provider(authority, "one bounded response")
    event = _Event(_TEST_TARGET, "message-candidate")
    candidate = await provider.generate_candidate(event, "c" * 64)

    assert candidate is not None
    assert candidate.consume_for_runtime(authority, "c" * 64) == "one bounded response"
    assert candidate.consume_for_runtime(authority, "c" * 64) is None
    assert await provider.generate_candidate(event, "c" * 64) is None
    assert fake_provider.calls == 1

    background = _Event(_TEST_TARGET, "message-background")
    background.is_background = True
    assert await provider.generate_candidate(background, "b" * 64) is None
    assert fake_provider.calls == 1
