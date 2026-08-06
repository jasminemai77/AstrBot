"""Fail-closed Gate 3D local Canary activation state machine.

This module intentionally has no platform, adapter, socket, or network import.
It validates the fixed Gate 3D authorization envelope and delegates only to an
already-controlled Gate 3B2 terminal-delivery boundary supplied by the runtime.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import secrets
from collections.abc import Awaitable, Callable
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from astrbot.core.agent.readiness_preflight import ReadinessResult, ReadinessVerdict
from astrbot.core.agent.secure_runtime_directory import (
    resolve_gate3d_runtime_directory,
)
from astrbot.core.agent.terminal_delivery import TerminalDeliveryResult

CANARY_TARGET_ALIAS = "qq_canary_group_01"
CANARY_TARGET_LAST4 = "8565"
CANARY_MESSAGE_SAFE_HASH = (
    "ce60423eb308ada2f9d43070909b3e75e16e21e4af3fde9a167e72520ad95cec"
)
_STATE_SCHEMA_VERSION = 1


class ActivationState(StrEnum):
    """Persisted one-shot authorization lifecycle states."""

    DISARMED = "DISARMED"
    ARMED = "ARMED"
    CLAIMED = "CLAIMED"
    TERMINAL = "TERMINAL"
    INVALIDATED = "INVALIDATED"
    AUTHORIZED = "ARMED"
    ATTEMPTED = "ATTEMPTED"


class ActivationReason(StrEnum):
    """Stable, redacted activation outcomes."""

    ACCEPTED = "ACCEPTED"
    DISABLED = "DISABLED"
    DISARMED = "DISARMED"
    INVALID_REQUEST = "INVALID_REQUEST"
    EXPIRED = "EXPIRED"
    BINDING_MISMATCH = "BINDING_MISMATCH"
    READINESS_NOT_READY = "READINESS_NOT_READY"
    STATE_UNAVAILABLE = "STATE_UNAVAILABLE"
    REPLAY_OR_CONCURRENT_CLAIM = "REPLAY_OR_CONCURRENT_CLAIM"
    DELIVERY_EXCEPTION = "DELIVERY_EXCEPTION"
    LEGACY_ENTRYPOINT_DISABLED = "LEGACY_ENTRYPOINT_DISABLED"
    PLATFORM_DISCONNECTED = "PLATFORM_DISCONNECTED"
    PLATFORM_INSTANCE_CHANGED = "PLATFORM_INSTANCE_CHANGED"
    SENDER_BINDING_CHANGED = "SENDER_BINDING_CHANGED"
    READY_MANIFEST_CHANGED = "READY_MANIFEST_CHANGED"


class ActivationStateError(RuntimeError):
    """Raised when a private one-shot state file cannot fail closed."""


@dataclass(frozen=True, slots=True)
class CanaryActivationRequest:
    """Fixed, redacted request schema for exactly one Canary authorization.

    The schema deliberately contains no full target identifier, message body,
    adapter choice, platform choice, credentials, or delivery options.
    """

    authorization_id: str
    nonce: str
    expires_at: datetime
    authorization_reference: str
    runtime_fingerprint: str
    source_fingerprint: str
    config_fingerprint: str
    target_alias: str = CANARY_TARGET_ALIAS
    target_last4: str = CANARY_TARGET_LAST4
    message_safe_hash: str = CANARY_MESSAGE_SAFE_HASH
    send_budget: int = 1
    retry_budget: int = 0
    timeout_seconds: int = 15

    def __post_init__(self) -> None:
        """Validate the immutable fixed-schema activation envelope.

        Raises:
            ValueError: If a required identity or frozen field is invalid.
        """

        for name in (
            "authorization_id",
            "nonce",
            "authorization_reference",
            "runtime_fingerprint",
            "source_fingerprint",
            "config_fingerprint",
        ):
            if not str(getattr(self, name)).strip():
                raise ValueError(f"{name} must be non-empty")
        if self.expires_at.tzinfo is None:
            raise ValueError("expires_at must be timezone-aware")
        if self.target_alias != CANARY_TARGET_ALIAS:
            raise ValueError("target_alias is frozen")
        if self.target_last4 != CANARY_TARGET_LAST4:
            raise ValueError("target_last4 is frozen")
        if self.message_safe_hash != CANARY_MESSAGE_SAFE_HASH:
            raise ValueError("message_safe_hash is frozen")
        if (
            self.send_budget != 1
            or self.retry_budget != 0
            or self.timeout_seconds != 15
        ):
            raise ValueError("delivery limits are frozen")


@dataclass(frozen=True, slots=True)
class CanaryFileActivationRequest:
    """Fixed local-file request that cannot choose any delivery parameter.

    Args:
        schema_version: Frozen file-transport schema version.
        pid: Runtime process identifier from the readiness manifest.
        readiness_nonce: One-time nonce emitted only in the active manifest.
        runtime_fingerprint: Active runtime binding.
        source_fingerprint: Active source binding.
        config_fingerprint: Active configuration binding.
        requested_at: UTC time when the request was atomically published.
        expires_at: UTC deadline for the request.
    """

    schema_version: int
    request_id: str
    pid: int
    readiness_nonce: str
    runtime_fingerprint: str
    source_fingerprint: str
    config_fingerprint: str
    requested_at: datetime
    expires_at: datetime

    def __post_init__(self) -> None:
        """Validate the narrow, redacted file-request schema."""

        if (
            self.schema_version != _STATE_SCHEMA_VERSION
            or self.pid <= 0
            or not self.request_id.strip()
        ):
            raise ValueError("file request schema is invalid")
        for name in (
            "readiness_nonce",
            "runtime_fingerprint",
            "source_fingerprint",
            "config_fingerprint",
        ):
            if not str(getattr(self, name)).strip():
                raise ValueError(f"{name} must be non-empty")
        if self.requested_at.tzinfo is None or self.expires_at.tzinfo is None:
            raise ValueError("file request timestamps must be timezone-aware")


@dataclass(frozen=True, slots=True)
class CanaryActivationPolicy:
    """Runtime-bound values that are compared before a claim can occur.

    The retained ``enabled`` value is compatibility-only; durable authorization
    is always read from the state store during a request claim.
    """

    enabled: bool
    expected_runtime_fingerprint: str
    expected_source_fingerprint: str
    expected_config_fingerprint: str


@dataclass(frozen=True, slots=True)
class ActivationReceipt:
    """Redacted result of one local activation request."""

    state: ActivationState | None
    reason: ActivationReason
    delivery_result: TerminalDeliveryResult | None = None


def _digest(value: str) -> str:
    """Return a one-way digest without persisting a raw authorization value."""

    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def default_activation_state_path() -> Path:
    """Return the non-Git runtime location for a future private state file.

    Returns:
        A path under the active AstrBot runtime data root. This helper performs
        no filesystem operation; default-disabled startup never creates it.
    """

    return resolve_gate3d_runtime_directory() / "authorization-state.json"


def arm_one_shot_canary(state_path: Path | None = None) -> str:
    """Arm one fresh authorization from the current authoritative manifest.

    Args:
        state_path: Optional isolated state path for tests.

    Returns:
        A fresh opaque request ID that must be published exactly once.

    Raises:
        ActivationStateError: If the manifest or lifecycle cannot be armed.
    """

    runtime_dir = resolve_gate3d_runtime_directory()
    try:
        manifest = json.loads((runtime_dir / "ready.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ActivationStateError("current readiness manifest is unavailable") from exc
    return AuthorizationCoordinator(
        state_path or default_activation_state_path()
    ).arm_one_shot_canary(manifest)


class AuthorizationCoordinator:
    """Own the sole durable Gate 3D authorization state transition.

    This coordinator is the only production object permitted to create, claim,
    recover, invalidate, or terminalize authorization state.  It intentionally
    has no platform or delivery import: live bindings are supplied by the
    lifecycle while its file lock is held.
    """

    def __init__(self, state_path: Path) -> None:
        self.state_path = state_path
        self.lock_path = state_path.with_suffix(f"{state_path.suffix}.lock")

    @contextmanager
    def _exclusive_lock(self) -> Any:
        """Acquire an exclusive process-safe lock without deleting stale locks.

        Yields:
            None while the caller owns the short critical section.

        Raises:
            ActivationStateError: If another owner or a stale lock is present.
        """

        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            descriptor = os.open(
                self.lock_path,
                os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                0o600,
            )
        except FileExistsError as exc:
            raise ActivationStateError("state lock is already present") from exc
        try:
            os.close(descriptor)
            yield
        finally:
            try:
                self.lock_path.unlink()
            except FileNotFoundError:
                pass

    def _read(self) -> dict[str, Any]:
        """Read and validate one redacted persistent state document.

        Returns:
            The validated state dictionary.

        Raises:
            ActivationStateError: If state is missing, malformed, or incompatible.
        """

        try:
            raw = self.state_path.read_text(encoding="utf-8")
            state = json.loads(raw)
        except (FileNotFoundError, OSError, json.JSONDecodeError) as exc:
            raise ActivationStateError("state is unavailable") from exc
        required = {
            "schema_version",
            "state",
            "authorization_hash",
            "nonce_hash",
            "request_hash",
            "runtime_pid",
            "runtime_fingerprint",
            "source_fingerprint",
            "config_fingerprint",
            "platform_instance_fingerprint",
            "target_hash",
            "message_hash",
            "expires_at",
            "budget_remaining",
        }
        if (
            not isinstance(state, dict)
            or set(state)
            - {
                *required,
                "terminal_outcome",
            }
            or not required.issubset(state)
        ):
            raise ActivationStateError("state schema is invalid")
        if state["schema_version"] != _STATE_SCHEMA_VERSION:
            raise ActivationStateError("state schema version is invalid")
        try:
            ActivationState(state["state"])
        except (TypeError, ValueError) as exc:
            raise ActivationStateError("state lifecycle is invalid") from exc
        if (
            not isinstance(state["authorization_hash"], str)
            or not isinstance(state["nonce_hash"], str)
            or state["budget_remaining"] not in {0, 1}
        ):
            raise ActivationStateError("state values are invalid")
        return state

    def _replace(self, state: dict[str, Any]) -> None:
        """Atomically replace state while retaining only redacted fields.

        Args:
            state: Fully validated replacement state.
        """

        temporary = self.state_path.with_suffix(
            f"{self.state_path.suffix}.{secrets.token_hex(8)}.tmp"
        )
        encoded = json.dumps(state, sort_keys=True, separators=(",", ":"))
        try:
            descriptor = os.open(
                temporary,
                os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                0o600,
            )
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.state_path)
            try:
                os.chmod(self.state_path, 0o600)
            except OSError:
                pass
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass

    def _write_recovery_receipt(self, state: dict[str, Any]) -> None:
        """Create one immutable recovery receipt while the state lock is owned.

        Args:
            state: The terminalized or invalidated state document.
        """

        receipts_dir = self.state_path.parent / "receipts"
        receipts_dir.mkdir(parents=True, exist_ok=True)
        receipt_path = receipts_dir / f"{state['request_hash']}.json"
        payload = json.dumps(
            {
                "delivery_status": "",
                "reason": "RECOVERY",
                "state": state["state"],
                "terminal_outcome": state.get("terminal_outcome", ""),
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        try:
            descriptor = os.open(
                receipt_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600
            )
        except FileExistsError:
            return
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            directory_descriptor = os.open(receipts_dir, os.O_RDONLY)
        except OSError:
            return
        try:
            os.fsync(directory_descriptor)
        finally:
            os.close(directory_descriptor)

    def _archive_current_state(self, state: dict[str, Any]) -> None:
        """Preserve an old authorization record before a new current record exists.

        Args:
            state: The validated state whose request hash names its immutable copy.

        Raises:
            ActivationStateError: If an existing archive conflicts or cannot be
                safely created.
        """

        history_dir = self.state_path.parent / "authorization-history"
        history_dir.mkdir(parents=True, exist_ok=True)
        archive_path = history_dir / f"{state['request_hash']}.json"
        try:
            payload = self.state_path.read_bytes()
        except OSError as exc:
            raise ActivationStateError(
                "current authorization cannot be archived"
            ) from exc
        try:
            descriptor = os.open(
                archive_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600
            )
        except FileExistsError:
            try:
                if archive_path.read_bytes() != payload:
                    raise ActivationStateError("authorization history conflict")
            except OSError as exc:
                raise ActivationStateError(
                    "authorization history is unavailable"
                ) from exc
            return
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())

    def initialize(self, request: CanaryActivationRequest) -> None:
        """Create the initial authorized state exactly once.

        Args:
            request: Explicit future authorization from the fixed schema.

        Raises:
            ActivationStateError: If a state file already exists or cannot be made.
        """

        with self._exclusive_lock():
            if self.state_path.exists():
                raise ActivationStateError("state already exists")
            self._replace(
                {
                    "schema_version": _STATE_SCHEMA_VERSION,
                    "state": ActivationState.ARMED.value,
                    "authorization_hash": _digest(request.authorization_id),
                    "nonce_hash": _digest(request.nonce),
                    "request_hash": _digest(request.nonce),
                    "runtime_pid": 0,
                    "runtime_fingerprint": request.runtime_fingerprint,
                    "source_fingerprint": request.source_fingerprint,
                    "config_fingerprint": request.config_fingerprint,
                    "platform_instance_fingerprint": "",
                    "target_hash": _digest(request.target_alias),
                    "message_hash": request.message_safe_hash,
                    "expires_at": request.expires_at.isoformat(),
                    "budget_remaining": 1,
                }
            )

    def arm_one_shot_canary(self, manifest: dict[str, Any]) -> str:
        """Atomically arm one fresh authorization bound to a live manifest.

        Args:
            manifest: Current readiness document read by the trusted caller.

        Returns:
            A fresh opaque request identifier.

        Raises:
            ActivationStateError: If the manifest is invalid or state is active.
        """

        required = {
            "pid",
            "runtime_fingerprint",
            "source_fingerprint",
            "config_fingerprint",
            "platform_instance_identity_hash",
            "activation_nonce",
            "target_safe_hash",
            "message_safe_hash",
            "expires_at",
            "send_budget",
            "retry_budget",
            "timeout_seconds",
        }
        if not required.issubset(manifest) or (
            manifest["send_budget"],
            manifest["retry_budget"],
            manifest["timeout_seconds"],
        ) != (1, 0, 15):
            raise ActivationStateError("manifest contract is invalid")
        expires_at = datetime.fromisoformat(str(manifest["expires_at"]))
        if expires_at.astimezone(UTC) <= datetime.now(UTC):
            raise ActivationStateError("manifest is expired")
        authorization_id = secrets.token_urlsafe(24)
        request_id = secrets.token_urlsafe(24)
        with self._exclusive_lock():
            if self.state_path.exists():
                current = self._read()
                if current["state"] in {
                    ActivationState.ARMED.value,
                    ActivationState.CLAIMED.value,
                }:
                    raise ActivationStateError("authorization already active")
                self._archive_current_state(current)
            self._replace(
                {
                    "schema_version": _STATE_SCHEMA_VERSION,
                    "state": ActivationState.ARMED.value,
                    "authorization_hash": _digest(authorization_id),
                    "nonce_hash": _digest(str(manifest["activation_nonce"])),
                    "request_hash": _digest(request_id),
                    "runtime_pid": int(manifest["pid"]),
                    "runtime_fingerprint": str(manifest["runtime_fingerprint"]),
                    "source_fingerprint": str(manifest["source_fingerprint"]),
                    "config_fingerprint": str(manifest["config_fingerprint"]),
                    "platform_instance_fingerprint": str(
                        manifest["platform_instance_identity_hash"]
                    ),
                    "target_hash": str(manifest["target_safe_hash"]),
                    "message_hash": str(manifest["message_safe_hash"]),
                    "expires_at": expires_at.isoformat(),
                    "budget_remaining": 1,
                }
            )
        return request_id

    def claim_one_shot(
        self,
        request: CanaryFileActivationRequest,
        manifest: dict[str, Any],
        live_bindings: dict[str, Any],
    ) -> tuple[ActivationState, str]:
        """Claim once after checking the live binding in one locked transition.

        Args:
            request: The atomically claimed local-file request.
            manifest: The readiness document freshly read by the transport.
            live_bindings: Current lifecycle-owned platform and sender binding.

        Returns:
            The durable claimed state and opaque authorization identity.

        Raises:
            ActivationStateError: If state, request, manifest, or live binding is
                stale, unavailable, or already consumed.
        """

        with self._exclusive_lock():
            state = self._read()
            if (
                state["state"] != ActivationState.ARMED.value
                or state["budget_remaining"] != 1
                or state["request_hash"] != _digest(request.request_id)
                or state["runtime_pid"] != request.pid
                or state["runtime_fingerprint"] != request.runtime_fingerprint
                or state["source_fingerprint"] != request.source_fingerprint
                or state["config_fingerprint"] != request.config_fingerprint
                or state["nonce_hash"] != _digest(request.readiness_nonce)
                or state["platform_instance_fingerprint"]
                != manifest.get("platform_instance_identity_hash")
                or state["target_hash"] != manifest.get("target_safe_hash")
                or state["message_hash"] != manifest.get("message_safe_hash")
                or live_bindings.get("runtime_pid") != request.pid
                or live_bindings.get("runtime_fingerprint")
                != request.runtime_fingerprint
                or live_bindings.get("source_fingerprint") != request.source_fingerprint
                or live_bindings.get("config_fingerprint") != request.config_fingerprint
                or live_bindings.get("platform_instance_identity_hash")
                != manifest.get("platform_instance_identity_hash")
                or live_bindings.get("ready_nonce_hash")
                != _digest(request.readiness_nonce)
                or live_bindings.get("platform_connected") is not True
                or live_bindings.get("sender_binding_current") is not True
                or datetime.fromisoformat(state["expires_at"]).astimezone(UTC)
                <= datetime.now(UTC)
            ):
                raise ActivationStateError("authorization binding is invalid")
            state["state"] = ActivationState.CLAIMED.value
            state["budget_remaining"] = 0
            authorization_identity = state["authorization_hash"]
            self._replace(state)
            reread = self._read()
            if (
                reread["state"] != ActivationState.CLAIMED.value
                or reread["budget_remaining"] != 0
            ):
                raise ActivationStateError("authorization claim verification failed")
        return ActivationState.CLAIMED, authorization_identity

    def transition(self, state: ActivationState, terminal_outcome: str = "") -> None:
        """Advance a claimed state without ever restoring its budget.

        Args:
            state: Next allowed lifecycle state.
            terminal_outcome: Redacted terminal type when state is TERMINAL.

        Raises:
            ActivationStateError: If the requested transition is invalid.
        """

        with self._exclusive_lock():
            current = self._read()
            allowed = {
                ActivationState.CLAIMED.value: ActivationState.TERMINAL.value,
                ActivationState.ATTEMPTED.value: ActivationState.TERMINAL.value,
            }
            if (
                allowed.get(current["state"]) != state.value
                or current["budget_remaining"] != 0
            ):
                raise ActivationStateError("state transition is invalid")
            current["state"] = state.value
            if state is ActivationState.TERMINAL:
                current["terminal_outcome"] = str(terminal_outcome)
            self._replace(current)

    def snapshot(self) -> dict[str, Any]:
        """Return a validated redacted state snapshot for verification."""

        return self._read().copy()

    def invalidate_for_runtime_stop(self) -> None:
        """Invalidate ARMED work or terminalize an interrupted claim as UNKNOWN."""

        with self._exclusive_lock():
            try:
                state = self._read()
            except ActivationStateError:
                return
            if state["state"] == ActivationState.ARMED.value:
                state["state"] = ActivationState.INVALIDATED.value
                state["terminal_outcome"] = "INVALIDATED"
            elif state["state"] == ActivationState.CLAIMED.value:
                state["state"] = ActivationState.TERMINAL.value
                state["terminal_outcome"] = "UNKNOWN"
            else:
                return
            self._replace(state)

    def recover_on_startup(self) -> None:
        """Persistently invalidate inherited work before a worker becomes ready.

        A prior runtime can never donate an ARMED authorization to a new PID.
        A prior CLAIMED attempt is terminalized as UNKNOWN because delivery may
        already have crossed the platform boundary.
        """

        if not self.state_path.exists():
            return
        with self._exclusive_lock():
            try:
                state = self._read()
            except ActivationStateError:
                state = {
                    "schema_version": _STATE_SCHEMA_VERSION,
                    "state": ActivationState.INVALIDATED.value,
                    "authorization_hash": _digest("invalid"),
                    "nonce_hash": _digest("invalid"),
                    "request_hash": _digest("invalid"),
                    "runtime_pid": 0,
                    "runtime_fingerprint": _digest("invalid"),
                    "source_fingerprint": _digest("invalid"),
                    "config_fingerprint": _digest("invalid"),
                    "platform_instance_fingerprint": _digest("invalid"),
                    "target_hash": _digest("invalid"),
                    "message_hash": _digest("invalid"),
                    "expires_at": datetime.now(UTC).isoformat(),
                    "budget_remaining": 0,
                    "terminal_outcome": "INVALIDATED",
                }
            else:
                if state["state"] == ActivationState.ARMED.value:
                    state["state"] = ActivationState.INVALIDATED.value
                    state["budget_remaining"] = 0
                    state["terminal_outcome"] = "INVALIDATED"
                elif state["state"] == ActivationState.CLAIMED.value:
                    state["state"] = ActivationState.TERMINAL.value
                    state["budget_remaining"] = 0
                    state["terminal_outcome"] = "UNKNOWN"
                else:
                    return
            self._replace(state)
            self._write_recovery_receipt(state)


# Compatibility name retained only for isolated offline tests.  It aliases the
# coordinator and exposes no legacy claim operation.
CanaryActivationStateStore = AuthorizationCoordinator


ReadinessProbe = Callable[[CanaryActivationRequest], ReadinessResult]
ControlledDelivery = Callable[
    [CanaryActivationRequest], Awaitable[TerminalDeliveryResult]
]


class CanaryActivationService:
    """Validate one local request and call only the supplied controlled boundary."""

    def __init__(
        self,
        policy: CanaryActivationPolicy,
        coordinator: AuthorizationCoordinator,
        readiness_probe: ReadinessProbe,
        controlled_delivery: ControlledDelivery,
        *,
        binding_lock: asyncio.Lock | None = None,
        live_bindings_supplier: Callable[[], dict[str, Any]] | None = None,
        manifest_supplier: Callable[[], dict[str, Any] | None] | None = None,
    ) -> None:
        self.policy = policy
        self.coordinator = coordinator
        self.readiness_probe = readiness_probe
        self.controlled_delivery = controlled_delivery
        self.binding_lock = binding_lock or asyncio.Lock()
        self.live_bindings_supplier = live_bindings_supplier or (lambda: {})
        self.manifest_supplier = manifest_supplier or (lambda: None)
        self._disabled = False

    def disable(self) -> None:
        """Fail closed before a runtime binding or transport is revoked."""

        self._disabled = True

    def _validate(
        self, request: CanaryActivationRequest, now: datetime
    ) -> ActivationReason | None:
        """Perform all non-mutating checks before the one-shot claim.

        Args:
            request: Candidate fixed-schema request.
            now: Time source supplied by the caller for deterministic tests.

        Returns:
            A rejection reason, or ``None`` when a claim may be attempted.
        """

        if self._disabled:
            return ActivationReason.DISABLED
        if request.expires_at.astimezone(UTC) <= now.astimezone(UTC):
            return ActivationReason.EXPIRED
        if (
            request.runtime_fingerprint != self.policy.expected_runtime_fingerprint
            or request.source_fingerprint != self.policy.expected_source_fingerprint
            or request.config_fingerprint != self.policy.expected_config_fingerprint
        ):
            return ActivationReason.BINDING_MISMATCH
        readiness = self.readiness_probe(request)
        if readiness.verdict is not ReadinessVerdict.READY_FOR_ONE_SHOT_CANARY:
            return ActivationReason.READINESS_NOT_READY
        return None

    async def activate(
        self, request: CanaryActivationRequest, *, now: datetime | None = None
    ) -> ActivationReceipt:
        """Claim once, route through the controlled boundary, and retain terminal state.

        Args:
            request: Fixed activation request accepted from a local named pipe.
            now: Optional UTC-aware clock used only for deterministic validation.

        Returns:
            A redacted receipt.  No rejected request invokes controlled delivery.
        """

        if not isinstance(request, CanaryActivationRequest):
            return ActivationReceipt(None, ActivationReason.INVALID_REQUEST)
        reason = self._validate(request, now or datetime.now(UTC))
        if reason is not None:
            return ActivationReceipt(None, reason)
        return ActivationReceipt(None, ActivationReason.LEGACY_ENTRYPOINT_DISABLED)

    async def activate_file(
        self,
        request: CanaryFileActivationRequest,
        manifest: dict[str, Any],
        *,
        now: datetime | None = None,
    ) -> ActivationReceipt:
        """Route one transport-validated file request through the existing boundary.

        Args:
            request: Exact local-file request after manifest binding validation.
            now: Optional UTC-aware clock used only for deterministic validation.

        Returns:
            A redacted terminal or rejection receipt.
        """

        if not isinstance(request, CanaryFileActivationRequest):
            return ActivationReceipt(None, ActivationReason.INVALID_REQUEST)
        if self._disabled:
            return ActivationReceipt(None, ActivationReason.DISABLED)
        if not self.coordinator.state_path.exists():
            return ActivationReceipt(None, ActivationReason.DISARMED)
        try:
            authorization_identity = self.coordinator.snapshot()["authorization_hash"]
            activation_request = CanaryActivationRequest(
                authorization_id=authorization_identity,
                nonce=request.readiness_nonce,
                expires_at=request.expires_at,
                authorization_reference="gate3d-file-transport",
                runtime_fingerprint=request.runtime_fingerprint,
                source_fingerprint=request.source_fingerprint,
                config_fingerprint=request.config_fingerprint,
            )
        except (ActivationStateError, KeyError, TypeError, ValueError):
            return ActivationReceipt(None, ActivationReason.STATE_UNAVAILABLE)
        reason = self._validate(activation_request, now or datetime.now(UTC))
        if reason is not None:
            return ActivationReceipt(None, reason)
        try:
            async with self.binding_lock:
                current_manifest = self.manifest_supplier()
                if current_manifest != manifest:
                    return ActivationReceipt(
                        None, ActivationReason.READY_MANIFEST_CHANGED
                    )
                live_bindings = self.live_bindings_supplier()
                live_bindings["ready_nonce_hash"] = _digest(
                    str(current_manifest.get("activation_nonce", ""))
                )
                self.coordinator.claim_one_shot(
                    request, current_manifest, live_bindings
                )
        except ActivationStateError as exc:
            category = (
                ActivationReason.REPLAY_OR_CONCURRENT_CLAIM
                if "claimed" in str(exc) or "lock" in str(exc)
                else ActivationReason.STATE_UNAVAILABLE
            )
            return ActivationReceipt(None, category)
        try:
            result = await self.controlled_delivery(activation_request)
        except Exception:
            self.coordinator.transition(ActivationState.TERMINAL, "EXCEPTION")
            return ActivationReceipt(
                ActivationState.TERMINAL, ActivationReason.DELIVERY_EXCEPTION
            )
        if not isinstance(result, TerminalDeliveryResult):
            self.coordinator.transition(ActivationState.TERMINAL, "INVALID_RECEIPT")
            return ActivationReceipt(
                ActivationState.TERMINAL, ActivationReason.DELIVERY_EXCEPTION
            )
        self.coordinator.transition(ActivationState.TERMINAL, result.status.value)
        return ActivationReceipt(
            ActivationState.TERMINAL, ActivationReason.ACCEPTED, result
        )


async def no_network_yield() -> None:
    """Provide an explicit test-only scheduling point with no I/O.

    This function exists solely to make concurrency tests deterministic; it does
    not open a connection, access a platform adapter, or create a process.
    """

    await asyncio.sleep(0)
