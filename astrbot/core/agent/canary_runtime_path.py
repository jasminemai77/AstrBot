"""Shared, local-only Gate 3D runtime-path contracts and composition helpers."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

CANARY_TARGET_ALIAS = "qq_canary_group_01"
CANARY_TARGET_LAST4 = "8565"
CANARY_MESSAGE_SAFE_HASH = (
    "ce60423eb308ada2f9d43070909b3e75e16e21e4af3fde9a167e72520ad95cec"
)
CANARY_CONTEXT_VERSION = 1


@dataclass(frozen=True, slots=True)
class CanaryActivationContext:
    """Immutable, redacted authorization binding for one Gate 3D attempt."""

    authorization_id: str
    nonce: str
    runtime_fingerprint: str
    source_fingerprint: str
    config_fingerprint: str
    authorization_evidence_reference: str
    expires_at: datetime
    target_alias: str = CANARY_TARGET_ALIAS
    target_last4: str = CANARY_TARGET_LAST4
    message_safe_hash: str = CANARY_MESSAGE_SAFE_HASH
    send_budget: int = 1
    retry_budget: int = 0
    timeout_seconds: int = 15
    kill_switch_engaged: bool = False
    gate_3d_authorized: bool = False
    context_version: int = CANARY_CONTEXT_VERSION

    def __post_init__(self) -> None:
        """Validate the closed Gate 3D context schema."""

        for field in (
            "authorization_id",
            "nonce",
            "runtime_fingerprint",
            "source_fingerprint",
            "config_fingerprint",
            "authorization_evidence_reference",
        ):
            if not str(getattr(self, field)).strip():
                raise ValueError(f"{field} must be non-empty")
        if self.expires_at.tzinfo is None:
            raise ValueError("expires_at must be timezone-aware")
        if (
            self.target_alias != CANARY_TARGET_ALIAS
            or self.target_last4 != CANARY_TARGET_LAST4
        ):
            raise ValueError("target binding is frozen")
        if self.message_safe_hash != CANARY_MESSAGE_SAFE_HASH:
            raise ValueError("message binding is frozen")
        if (self.send_budget, self.retry_budget, self.timeout_seconds) != (1, 0, 15):
            raise ValueError("delivery limits are frozen")
        if self.context_version != CANARY_CONTEXT_VERSION:
            raise ValueError("context_version is frozen")

    def is_current(
        self, *, now: datetime, runtime: str, config: str, target: str
    ) -> bool:
        """Return whether all runtime-visible Canary bindings remain valid."""

        return (
            self.gate_3d_authorized
            and not self.kill_switch_engaged
            and self.expires_at.astimezone(UTC) > now.astimezone(UTC)
            and self.runtime_fingerprint == runtime
            and self.config_fingerprint == config
            and str(target).endswith(self.target_last4)
            and self.context_version == CANARY_CONTEXT_VERSION
        )


def runtime_fingerprint(source_fingerprint: str, config_fingerprint: str) -> str:
    """Return a deterministic runtime binding without exposing configuration."""

    return hashlib.sha256(
        f"{source_fingerprint}:{config_fingerprint}".encode()
    ).hexdigest()


def resolve_private_canary_target(config: dict[str, Any]) -> str | None:
    """Resolve exactly one numeric private-whitelist target without logging it.

    Args:
        config: Existing private AstrBot configuration loaded by the runtime.

    Returns:
        The internal target only when the frozen whitelist rule is satisfied.
    """

    settings = config.get("platform_settings", {})
    if (
        not isinstance(settings, dict)
        or settings.get("enable_id_white_list") is not True
    ):
        return None
    values = settings.get("id_whitelist", ())
    if not isinstance(values, list):
        return None
    candidates = [
        str(value).strip() for value in values if str(value).strip().isdigit()
    ]
    if len(candidates) != 1 or not candidates[0].endswith(CANARY_TARGET_LAST4):
        return None
    return candidates[0]


class CanaryRuntimePath:
    """Default-disabled lifecycle-owned composition holder for the local path."""

    def __init__(
        self,
        config: dict[str, Any],
        platform_manager: Any,
        *,
        source_fingerprint: str = "gate3d-runtime-path-v1",
        runtime_epoch: str = "",
        config_fingerprint: str | None = None,
        injected_sender: Any = None,
        transport_factory: Any = None,
        state_path: Path | None = None,
        binding_lock: asyncio.Lock | None = None,
    ) -> None:
        self.config = config
        self.platform_manager = platform_manager
        self.source_fingerprint = source_fingerprint
        self.runtime_epoch = runtime_epoch
        self._static_config_fingerprint = config_fingerprint is not None
        self.config_fingerprint = (
            config_fingerprint
            or hashlib.sha256(
                json.dumps(config, sort_keys=True, default=str).encode("utf-8")
            ).hexdigest()
        )
        runtime_source = self.source_fingerprint
        if self.runtime_epoch:
            runtime_source = f"{runtime_source}:{self.runtime_epoch}"
        self.runtime_fingerprint = runtime_fingerprint(
            runtime_source, self.config_fingerprint
        )
        self._injected_state_path = state_path is not None
        if state_path is None:
            from astrbot.core.agent.canary_activation import (
                default_activation_state_path,
            )

            state_path = default_activation_state_path()
        self.state_path = state_path
        self.injected_sender = injected_sender
        self.transport_factory = transport_factory
        self.binding_lock = binding_lock or asyncio.Lock()
        self.transport: Any = None
        self.service: Any = None
        self.target: str | None = None
        self.enabled = False
        self.transport_start_failure_reason = ""
        self.transport_start_failure_exception_type = ""
        self.transport_start_failure_function = ""

    def current_config_fingerprint(self) -> str:
        """Re-read the configuration binding used by the frozen sender."""

        if self._static_config_fingerprint:
            return self.config_fingerprint
        return hashlib.sha256(
            json.dumps(self.config, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()

    def current_runtime_fingerprint(self) -> str:
        """Re-read the runtime binding used by the frozen sender."""

        runtime_source = self.source_fingerprint
        if self.runtime_epoch:
            runtime_source = f"{runtime_source}:{self.runtime_epoch}"
        return runtime_fingerprint(runtime_source, self.current_config_fingerprint())

    def current_target(self) -> str | None:
        """Re-resolve the sole private target before a file activation claim."""

        return resolve_private_canary_target(self.config)

    def current_platform_instance_hash(self) -> str:
        """Return the current bound platform identity without exposing it."""

        sender = self.injected_sender
        identity = getattr(sender, "_platform_identity", None)
        if sender is None or identity is None:
            return ""
        return hashlib.sha256(str(identity).encode("utf-8")).hexdigest()

    def sender_binding_current(self) -> bool:
        """Return whether the frozen sender still owns one running platform."""

        sender = self.injected_sender
        platform = getattr(sender, "_platform", None)
        manager = getattr(sender, "_manager", None)
        try:
            from astrbot.core.platform.platform import PlatformStatus

            return bool(
                sender is not None
                and platform is not None
                and manager is self.platform_manager
                and platform in manager.get_insts()
                and platform.status is PlatformStatus.RUNNING
                and self.current_platform_instance_hash()
                == getattr(
                    sender,
                    "_platform_identity_hash",
                    self.current_platform_instance_hash(),
                )
            )
        except (AttributeError, TypeError):
            return False

    def current_claim_bindings(self) -> dict[str, Any]:
        """Return the live redacted bindings checked immediately before claim."""

        sender = self.injected_sender
        platform = getattr(sender, "_platform", None)
        return {
            "runtime_pid": os.getpid(),
            "runtime_fingerprint": self.current_runtime_fingerprint(),
            "source_fingerprint": self.source_fingerprint,
            "config_fingerprint": self.current_config_fingerprint(),
            "platform_instance_identity_hash": self.current_platform_instance_hash(),
            "platform_connected": self.sender_binding_current(),
            "sender_binding_current": self.sender_binding_current(),
            "platform_object_present": platform is not None,
        }

    @property
    def transport_task_running(self) -> bool:
        """Return whether the lifecycle-owned file worker task is still running."""

        return bool(self.transport is not None and self.transport.task_running)

    @property
    def activation_transport_ready(self) -> bool:
        """Return whether the local file transport owns a current manifest."""

        return bool(self.transport is not None and self.transport.ready)

    async def start(self) -> bool:
        """Compose a fail-closed local file transport without authorizing activation.

        This method performs no platform send, connection, or authorization
        creation. A missing authorization state remains fail-closed while the
        lifecycle-owned file transport can still reject a published request.
        """

        target = resolve_private_canary_target(self.config)
        if target is None or self.injected_sender is None:
            return False
        from astrbot.core.agent.canary_activation import (
            AuthorizationCoordinator,
            CanaryActivationPolicy,
            CanaryActivationService,
        )
        from astrbot.core.agent.canary_activation_file import (
            CanaryActivationFileTransport,
        )

        self.target = target
        if not self._injected_state_path:
            AuthorizationCoordinator(self.state_path).recover_on_startup()
        self.service = CanaryActivationService(
            CanaryActivationPolicy(
                True,
                expected_runtime_fingerprint=self.runtime_fingerprint,
                expected_source_fingerprint=self.source_fingerprint,
                expected_config_fingerprint=self.config_fingerprint,
            ),
            AuthorizationCoordinator(self.state_path),
            self._readiness_probe,
            self._controlled_delivery,
            binding_lock=self.binding_lock,
            live_bindings_supplier=self.current_claim_bindings,
            manifest_supplier=lambda: (
                self.transport.current_manifest()
                if self.transport is not None
                else None
            ),
        )
        try:
            self.transport = (
                self.transport_factory(self.service, self)
                if self.transport_factory is not None
                else CanaryActivationFileTransport(self.service, self)
            )
            self.enabled = await self.transport.start()
            if not self.enabled:
                self.transport_start_failure_reason = getattr(
                    self.transport,
                    "start_failure_reason",
                    "UNEXPECTED_FILE_TRANSPORT_EXCEPTION",
                )
                self.transport_start_failure_exception_type = getattr(
                    self.transport, "start_failure_exception_type", ""
                )
                self.transport_start_failure_function = getattr(
                    self.transport, "start_failure_function", "start"
                )
        except Exception as exc:
            self.transport = None
            self.enabled = False
            self.transport_start_failure_reason = "UNEXPECTED_FILE_TRANSPORT_EXCEPTION"
            self.transport_start_failure_exception_type = type(exc).__name__
            self.transport_start_failure_function = "start"
        return self.enabled

    def _context(self, request: Any) -> CanaryActivationContext:
        """Build the sole immutable context from a validated fixed request."""

        return CanaryActivationContext(
            authorization_id=request.authorization_id,
            nonce=request.nonce,
            runtime_fingerprint=request.runtime_fingerprint,
            source_fingerprint=request.source_fingerprint,
            config_fingerprint=request.config_fingerprint,
            authorization_evidence_reference=request.authorization_reference,
            expires_at=request.expires_at,
            gate_3d_authorized=True,
        )

    def _readiness_probe(self, request: Any) -> Any:
        """Run the existing Gate 3C evaluator using only the fixed context."""

        from astrbot.core.agent.readiness_preflight import (
            AdapterCapability,
            DeliveryRoute,
            FailureBudget,
            ReadinessLedger,
            ReadinessPolicy,
            ReadinessRequest,
            evaluate_readiness,
        )

        context = self._context(request)
        return evaluate_readiness(
            ReadinessRequest(
                run_id=request.authorization_id,
                input_id=request.nonce,
                adapter_id="aiocqhttp",
                target=self.target or "",
                route=DeliveryRoute.TERMINAL,
                runtime_fingerprint=self.runtime_fingerprint,
                config_fingerprint=self.config_fingerprint,
                capability=AdapterCapability(
                    "aiocqhttp", frozenset({DeliveryRoute.TERMINAL})
                ),
                activation_requested=True,
                canary_context=context,
            ),
            ReadinessPolicy(
                frozenset({"aiocqhttp"}),
                frozenset({self.target or ""}),
                self.runtime_fingerprint,
                self.config_fingerprint,
                "SHADOW",
                "DEPLOYMENT_NO_GO",
                False,
            ),
            FailureBudget(1),
            ReadinessLedger(),
        )

    async def _controlled_delivery(self, request: Any) -> Any:
        """Execute the fixed context through existing ClaimGuard and Gate 3B2."""

        from astrbot.core.agent.claim_context import (
            ClaimContext,
            ClaimType,
            CompletionDecisionSnapshot,
            DeliveryCandidate,
            DeliverySurface,
            ObserverStatus,
            RunIdentitySnapshot,
        )
        from astrbot.core.agent.terminal_delivery import (
            TerminalDeliveryComponent,
            TerminalDeliveryLedger,
            TerminalDeliveryRequest,
            component_content_digest,
            execute_terminal_delivery,
        )

        context = self._context(request)
        identity = RunIdentitySnapshot(
            request.authorization_id,
            request.authorization_id,
            self.runtime_fingerprint,
            request.config_fingerprint,
        )
        claim_context = ClaimContext(
            1,
            identity,
            CompletionDecisionSnapshot("SATISFIED", "gate3d", ""),
            False,
            (),
            (),
            1,
        )
        candidate = DeliveryCandidate(
            "gate3d-canary",
            request.config_fingerprint,
            identity,
            DeliverySurface.TERMINAL_RESPONSE,
            (ClaimType.SAFE_NON_EXECUTIONAL,),
            CANARY_MESSAGE_SAFE_HASH,
            None,
            None,
            1,
            True,
            True,
            True,
            "post_completion",
            ObserverStatus.MATCHED,
        )

        async def sender(_attempt: Any) -> Any:
            from astrbot.core.agent.terminal_delivery import (
                DeliveryBoundaryOutcome,
                DeliveryReceiptStatus,
            )

            try:
                await self.injected_sender.send_once()
            except TimeoutError:
                return DeliveryBoundaryOutcome(DeliveryReceiptStatus.UNKNOWN)
            return DeliveryBoundaryOutcome(DeliveryReceiptStatus.CONFIRMED)

        return await execute_terminal_delivery(
            TerminalDeliveryRequest(
                candidate,
                claim_context,
                request.nonce,
                self.target or "",
                (
                    TerminalDeliveryComponent(
                        "text", component_content_digest(CANARY_MESSAGE_SAFE_HASH)
                    ),
                ),
                canary_context=context,
            ),
            TerminalDeliveryLedger(),
            canary_sender=sender,
        )

    async def handle_one_shot_activation(self, request: Any) -> Any:
        """Route one already-decoded local request through the sole owner."""

        if not self.enabled or self.service is None:
            return None
        return await self.service.activate(request)

    async def close(self) -> None:
        """Close the file transport without touching any platform runtime."""

        from astrbot.core.agent.canary_activation import AuthorizationCoordinator

        if self.service is not None:
            self.service.disable()
        AuthorizationCoordinator(self.state_path).invalidate_for_runtime_stop()
        if self.transport is not None:
            await self.transport.close()
        self.transport = None
        self.service = None
        self.enabled = False
