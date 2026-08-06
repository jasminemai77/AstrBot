"""Internal one-shot sender bound to an existing platform instance."""

from __future__ import annotations

import asyncio
import hashlib

from astrbot.core.operations.mode_controller import get_operational_mode_controller
from astrbot.core.platform.controlled_outbound_sender import (
    ControlledOutboundSender,
    ValidatedOutboundEnvelopeFactory,
    _gate3_factory_capability,
)

_GATE3_FIXED_MESSAGE = "【AstrBot Canary】这是一条受控发送测试消息，无需回复。"
_GATE3_CONTRACT_HASH = (
    "ce60423eb308ada2f9d43070909b3e75e16e21e4af3fde9a167e72520ad95cec"
)


class FrozenCanarySender:
    """Expose only one fixed Canary delivery through an existing platform."""

    def __init__(
        self,
        manager,
        platform,
        target: str,
        runtime_fingerprint: str,
        config_fingerprint: str,
        target_supplier,
        runtime_fingerprint_supplier,
        config_fingerprint_supplier,
    ) -> None:
        self._manager = manager
        self._platform = platform
        self._target = target
        self._manager_identity = id(manager)
        self._platform_identity = id(platform)
        self._platform_id = platform.meta().id
        self._target_binding = target
        self._runtime_fingerprint = runtime_fingerprint
        self._config_fingerprint = config_fingerprint
        self._target_supplier = target_supplier
        self._runtime_fingerprint_supplier = runtime_fingerprint_supplier
        self._config_fingerprint_supplier = config_fingerprint_supplier
        self._used = False
        self._invalidated = False
        self._controlled_sender = ControlledOutboundSender(
            manager,
            platform,
            runtime_instance_hash_supplier=lambda: self._runtime_fingerprint_supplier(),
            platform_binding_hash_supplier=lambda: hashlib.sha256(
                str(id(self._platform)).encode()
            ).hexdigest(),
            sender_binding_hash_supplier=lambda: hashlib.sha256(
                f"{id(self._manager)}:{id(self._platform)}".encode()
            ).hexdigest(),
            mode_controller=get_operational_mode_controller(),
        )

    def invalidate(self) -> None:
        """Permanently disable the sender when its lifecycle owner stops."""

        self._invalidated = True

    async def send_once(self) -> None:
        """Send the frozen single text once, rejecting stale or reused state."""

        from astrbot.core.operations.mode_controller import (
            get_operational_mode_controller,
        )
        from astrbot.core.operations.outbound_evidence import OutboundEvidenceRecorder
        from astrbot.core.operations.shadow_events import record_persistent_shadow_event
        from astrbot.core.platform.platform import PlatformStatus

        decision = get_operational_mode_controller().authorize_outbound()
        if not decision.allowed:
            OutboundEvidenceRecorder().shadow_denied(
                f"frozen-canary:{self._platform_identity}"
            )
            record_persistent_shadow_event(
                "SHADOW_OUTBOUND_DENIED", f"frozen-canary:{self._platform_identity}"
            )
            raise PermissionError(decision.reason)
        meta = self._platform.meta()
        if (
            self._used
            or self._invalidated
            or id(self._manager) != self._manager_identity
            or id(self._platform) != self._platform_identity
            or self._platform not in self._manager.get_insts()
            or self._platform.status is not PlatformStatus.RUNNING
            or meta.name != "aiocqhttp"
            or meta.id != self._platform_id
            or self._target != self._target_binding
            or self._target_supplier() != self._target_binding
            or self._runtime_fingerprint_supplier() != self._runtime_fingerprint
            or self._config_fingerprint_supplier() != self._config_fingerprint
        ):
            raise RuntimeError("frozen canary sender is unavailable")
        self._used = True
        envelope = ValidatedOutboundEnvelopeFactory._gate3_canary(
            capability=_gate3_factory_capability(),
            target=self._target_binding,
            response=_GATE3_FIXED_MESSAGE,
            runtime_instance_hash=self._runtime_fingerprint,
            platform_binding_hash=hashlib.sha256(
                str(self._platform_identity).encode()
            ).hexdigest(),
            sender_binding_hash=hashlib.sha256(
                f"{self._manager_identity}:{self._platform_identity}".encode()
            ).hexdigest(),
            contract_hash=_GATE3_CONTRACT_HASH,
        )
        self._controlled_sender._wait_for = asyncio.wait_for
        await self._controlled_sender.send_envelope(envelope)
