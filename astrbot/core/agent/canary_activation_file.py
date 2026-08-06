"""Local atomic-file activation transport for the fixed Gate 3D Canary."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import Enum
from pathlib import Path
from typing import Any

from astrbot.core.agent.canary_activation import (
    ActivationReason,
    CanaryActivationService,
    CanaryFileActivationRequest,
)
from astrbot.core.agent.canary_runtime_path import CANARY_MESSAGE_SAFE_HASH
from astrbot.core.agent.secure_runtime_directory import (
    PosixSecureRuntimeDirectory,
    SecureDirectoryResult,
    WindowsSecureRuntimeDirectory,
    resolve_gate3d_runtime_directory,
)

FILE_SCHEMA_VERSION = 1
POLL_INTERVAL_SECONDS = 0.1
READINESS_TTL_SECONDS = 300

_REQUEST_FIELDS = frozenset(
    {
        "request_id",
        "schema_version",
        "pid",
        "readiness_nonce",
        "runtime_fingerprint",
        "source_fingerprint",
        "config_fingerprint",
        "requested_at",
        "expires_at",
    }
)


class FileActivationRequestError(ValueError):
    """Raised when an activation file does not match the frozen schema."""


class FileTransportStartFailure(str, Enum):
    """Safe, non-sensitive reasons why local readiness could not start."""

    RUNTIME_DIRECTORY_CREATE_FAILED = "RUNTIME_DIRECTORY_CREATE_FAILED"
    RUNTIME_DIRECTORY_ACL_FAILED = "RUNTIME_DIRECTORY_ACL_FAILED"
    READINESS_BUILD_FAILED = "READINESS_BUILD_FAILED"
    READINESS_TEMP_WRITE_FAILED = "READINESS_TEMP_WRITE_FAILED"
    READINESS_ATOMIC_REPLACE_FAILED = "READINESS_ATOMIC_REPLACE_FAILED"
    FILE_WORKER_START_FAILED = "FILE_WORKER_START_FAILED"
    RUNTIME_BINDING_INVALID = "RUNTIME_BINDING_INVALID"
    PLATFORM_BINDING_CHANGED = "PLATFORM_BINDING_CHANGED"
    UNEXPECTED_FILE_TRANSPORT_EXCEPTION = "UNEXPECTED_FILE_TRANSPORT_EXCEPTION"


class FileTransportStartError(OSError):
    """Attach a safe start-stage reason without retaining exception messages."""

    def __init__(self, reason: FileTransportStartFailure, function: str) -> None:
        super().__init__(reason.value)
        self.reason = reason
        self.function = function


class _TestSecureRuntimeDirectory:
    """Isolated ACL seam used only by explicit temporary-directory tests."""

    def __init__(self, directory: Path, setter: Any) -> None:
        self.directory = directory
        self._setter = setter

    def ensure(self) -> SecureDirectoryResult:
        """Create the injected test directory and return a redacted result."""

        try:
            self.directory.mkdir(parents=True, exist_ok=True)
        except OSError:
            return SecureDirectoryResult(
                False,
                "CREATE_DIRECTORY",
                "RUNTIME_DIRECTORY_CREATE_FAILED",
                False,
                False,
                0,
            )
        try:
            ready = bool(self._setter(self.directory))
        except Exception:
            ready = False
        return SecureDirectoryResult(
            ready,
            "VERIFY_DACL",
            None if ready else "DACL_VERIFICATION_FAILED",
            ready,
            ready,
            0 if ready else 1,
        )


@dataclass(frozen=True, slots=True)
class FileActivationReceipt:
    """Redacted terminal result persisted after one claimed request."""

    reason: ActivationReason
    state: str = ""
    delivery_status: str = ""

    def as_dict(self) -> dict[str, str]:
        """Return only non-sensitive receipt fields."""

        return {
            "delivery_status": self.delivery_status,
            "reason": self.reason.value,
            "state": self.state,
        }


class CanaryActivationFileTransport:
    """Lifecycle-owned local file transport with atomic claim semantics."""

    def __init__(
        self,
        service: CanaryActivationService,
        runtime_path: Any,
        *,
        runtime_dir: Path | None = None,
        acl_setter: Any = None,
        secure_directory: Any = None,
    ) -> None:
        self.service = service
        self.runtime_path = runtime_path
        self.runtime_dir = resolve_gate3d_runtime_directory(runtime_dir)
        self.ready_path = self.runtime_dir / "ready.json"
        self.request_path = self.runtime_dir / "activate.request.json"
        self.request_tmp_path = self.runtime_dir / "activate.request.tmp"
        self.processing_path = self.runtime_dir / "activate.processing.json"
        self.requests_dir = self.runtime_dir / "requests"
        self.receipts_dir = self.runtime_dir / "receipts"
        self.receipt_path = self.receipts_dir / "pending.json"
        self._terminal_request_hash = "pending"
        if secure_directory is not None:
            self._secure_directory = secure_directory
        elif acl_setter is not None:
            self._secure_directory = _TestSecureRuntimeDirectory(
                self.runtime_dir, acl_setter
            )
        elif os.name == "nt":
            self._secure_directory = WindowsSecureRuntimeDirectory(self.runtime_dir)
        else:
            self._secure_directory = PosixSecureRuntimeDirectory(self.runtime_dir)
        self._closed = True
        self._task: asyncio.Task[None] | None = None
        self._manifest: dict[str, Any] | None = None
        self.error = ""
        self.start_failure_reason = ""
        self.start_failure_exception_type = ""
        self.start_failure_function = ""
        self.secure_directory_result: SecureDirectoryResult | None = None

    @property
    def ready(self) -> bool:
        """Return whether this lifecycle owns a current readiness manifest."""

        return (
            not self._closed and self._manifest is not None and self.ready_path.exists()
        )

    @property
    def task_running(self) -> bool:
        """Return whether the lifecycle-owned polling task is alive."""

        return self._task is not None and not self._task.done()

    @property
    def consumed_path(self) -> Path:
        """Return the request-specific consumed audit path for test inspection."""

        return self.requests_dir / f"{self._terminal_request_hash}.consumed.json"

    @property
    def rejected_path(self) -> Path:
        """Return the request-specific rejected audit path for test inspection."""

        return self.requests_dir / f"{self._terminal_request_hash}.rejected.json"

    def _replace_json(self, path: Path, payload: dict[str, Any]) -> None:
        """Atomically write one redacted JSON document with owner-only mode."""

        temporary = path.with_name(f"{path.name}.{secrets.token_hex(8)}.tmp")
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        try:
            try:
                descriptor = os.open(
                    temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600
                )
            except OSError as exc:
                raise FileTransportStartError(
                    FileTransportStartFailure.READINESS_TEMP_WRITE_FAILED,
                    "_replace_json",
                ) from exc
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.replace(temporary, path)
            except OSError as exc:
                raise FileTransportStartError(
                    FileTransportStartFailure.READINESS_ATOMIC_REPLACE_FAILED,
                    "_replace_json",
                ) from exc
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass

    def _write_receipt_exclusive(self, path: Path, payload: dict[str, Any]) -> bool:
        """Create one immutable receipt without replacing any existing terminal.

        Args:
            path: Request-hash receipt destination under the secure directory.
            payload: Redacted terminal receipt payload.

        Returns:
            ``True`` for a new or byte-equivalent idempotent receipt.

        Raises:
            FileActivationRequestError: If another payload already owns the path.
        """

        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        try:
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            try:
                existing = path.read_text(encoding="utf-8")
            except OSError as exc:
                raise FileActivationRequestError("receipt is unavailable") from exc
            if existing != encoded:
                raise FileActivationRequestError("RECEIPT_CONFLICT_FAIL_CLOSED")
            return True
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            directory_descriptor = os.open(self.receipts_dir, os.O_RDONLY)
        except OSError:
            return True
        try:
            os.fsync(directory_descriptor)
        finally:
            os.close(directory_descriptor)
        return True

    def _build_readiness_manifest(self) -> dict[str, Any]:
        """Build one redacted manifest from a validated in-memory binding."""

        sender = self.runtime_path.injected_sender
        target = self.runtime_path.target
        runtime_fingerprint = self.runtime_path.runtime_fingerprint
        source_fingerprint = self.runtime_path.source_fingerprint
        config_fingerprint = self.runtime_path.config_fingerprint
        if (
            sender is None
            or not isinstance(target, str)
            or not target
            or not all(
                isinstance(value, str) and value
                for value in (
                    runtime_fingerprint,
                    source_fingerprint,
                    config_fingerprint,
                )
            )
        ):
            raise FileTransportStartError(
                FileTransportStartFailure.RUNTIME_BINDING_INVALID,
                "_build_readiness_manifest",
            )
        now = datetime.now(UTC)
        platform_identity = getattr(sender, "_platform_identity", id(sender))
        return {
            "activation_nonce": secrets.token_urlsafe(32),
            "config_fingerprint": config_fingerprint,
            "created_at": now.isoformat(),
            "expires_at": (now + timedelta(seconds=READINESS_TTL_SECONDS)).isoformat(),
            "message_safe_hash": CANARY_MESSAGE_SAFE_HASH,
            "pid": os.getpid(),
            "platform_instance_identity_hash": hashlib.sha256(
                str(platform_identity).encode("utf-8")
            ).hexdigest(),
            "retry_budget": 0,
            "runtime_fingerprint": runtime_fingerprint,
            "runtime_path_composed": True,
            "schema_version": FILE_SCHEMA_VERSION,
            "send_budget": 1,
            "sender_ready": True,
            "source_fingerprint": source_fingerprint,
            "target_safe_hash": hashlib.sha256(target.encode("utf-8")).hexdigest(),
            "timeout_seconds": 15,
        }

    def _record_start_failure(
        self,
        reason: FileTransportStartFailure,
        exception: BaseException | None,
        function: str,
    ) -> None:
        """Close and retain only safe failure metadata for the Lifecycle log."""

        self._closed = True
        self._manifest = None
        self.start_failure_reason = reason.value
        self.start_failure_exception_type = (
            type(exception).__name__ if exception is not None else ""
        )
        self.start_failure_function = function
        try:
            self.ready_path.unlink()
        except FileNotFoundError:
            pass

    async def start(self) -> bool:
        """Create readiness atomically and start a non-blocking polling task."""

        self.secure_directory_result = self._secure_directory.ensure()
        if not self.secure_directory_result.ready:
            failure = (
                FileTransportStartFailure.RUNTIME_DIRECTORY_CREATE_FAILED
                if self.secure_directory_result.reason
                == "RUNTIME_DIRECTORY_CREATE_FAILED"
                else FileTransportStartFailure.RUNTIME_DIRECTORY_ACL_FAILED
            )
            self._record_start_failure(
                failure,
                None,
                "SecureRuntimeDirectory.ensure",
            )
            return False
        self.receipts_dir.mkdir(parents=True, exist_ok=True)
        self.requests_dir.mkdir(parents=True, exist_ok=True)
        try:
            self._manifest = self._build_readiness_manifest()
        except FileTransportStartError as exc:
            self._record_start_failure(exc.reason, exc, exc.function)
            return False
        except (TypeError, ValueError, AttributeError) as exc:
            self._record_start_failure(
                FileTransportStartFailure.READINESS_BUILD_FAILED,
                exc,
                "_build_readiness_manifest",
            )
            return False
        try:
            self._replace_json(self.ready_path, self._manifest)
        except FileTransportStartError as exc:
            self._record_start_failure(exc.reason, exc, exc.function)
            return False
        except OSError as exc:
            self._record_start_failure(
                FileTransportStartFailure.UNEXPECTED_FILE_TRANSPORT_EXCEPTION,
                exc,
                "_replace_json",
            )
            return False
        self._closed = False
        worker = self._run()
        try:
            self._task = asyncio.create_task(
                worker, name="gate3d_activation_file_transport"
            )
            self._task.add_done_callback(self._observe_task)
        except (RuntimeError, TypeError) as exc:
            worker.close()
            self._record_start_failure(
                FileTransportStartFailure.FILE_WORKER_START_FAILED,
                exc,
                "start",
            )
            return False
        return True

    def _observe_task(self, task: asyncio.Task[None]) -> None:
        """Fail closed if the polling task exits unexpectedly."""

        if task.cancelled():
            return
        try:
            task.result()
        except Exception as exc:
            self.error = type(exc).__name__
            self._closed = True
            try:
                self.ready_path.unlink()
            except FileNotFoundError:
                pass

    def _decode_request(self, payload: bytes) -> CanaryFileActivationRequest:
        """Decode only the exact redacted request schema."""

        try:
            decoded = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FileActivationRequestError("request JSON is invalid") from exc
        if not isinstance(decoded, dict) or set(decoded) != _REQUEST_FIELDS:
            raise FileActivationRequestError("request schema is invalid")
        try:
            return CanaryFileActivationRequest(
                schema_version=decoded["schema_version"],
                request_id=decoded["request_id"],
                pid=decoded["pid"],
                readiness_nonce=decoded["readiness_nonce"],
                runtime_fingerprint=decoded["runtime_fingerprint"],
                source_fingerprint=decoded["source_fingerprint"],
                config_fingerprint=decoded["config_fingerprint"],
                requested_at=datetime.fromisoformat(decoded["requested_at"]),
                expires_at=datetime.fromisoformat(decoded["expires_at"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise FileActivationRequestError("request values are invalid") from exc

    def _matches_manifest(self, request: CanaryFileActivationRequest) -> bool:
        """Verify all current local bindings before the service sees a request."""

        if self._manifest is None:
            return False
        try:
            current_manifest = json.loads(self.ready_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False
        now = datetime.now(UTC)
        try:
            manifest_expiry = datetime.fromisoformat(self._manifest["expires_at"])
        except (KeyError, TypeError, ValueError):
            return False
        return (
            not self._closed
            and current_manifest == self._manifest
            and request.pid == self._manifest["pid"]
            and request.readiness_nonce == self._manifest["activation_nonce"]
            and request.runtime_fingerprint == self._manifest["runtime_fingerprint"]
            and request.source_fingerprint == self._manifest["source_fingerprint"]
            and request.config_fingerprint == self._manifest["config_fingerprint"]
            and request.requested_at.astimezone(UTC) <= now
            and request.expires_at.astimezone(UTC) > now
            and manifest_expiry.astimezone(UTC) > now
            and self.runtime_path.current_runtime_fingerprint()
            == self._manifest["runtime_fingerprint"]
            and self.runtime_path.current_config_fingerprint()
            == self._manifest["config_fingerprint"]
            and hashlib.sha256(
                str(self.runtime_path.current_target() or "").encode("utf-8")
            ).hexdigest()
            == self._manifest["target_safe_hash"]
            and self._manifest["message_safe_hash"] == CANARY_MESSAGE_SAFE_HASH
            and getattr(
                self.runtime_path,
                "current_platform_instance_hash",
                lambda: self._manifest["platform_instance_identity_hash"],
            )()
            == self._manifest["platform_instance_identity_hash"]
            and getattr(self.runtime_path, "sender_binding_current", lambda: True)()
        )

    def current_manifest(self) -> dict[str, Any] | None:
        """Read the current manifest only when it matches this worker binding."""

        if self._manifest is None:
            return None
        try:
            candidate = json.loads(self.ready_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return candidate if candidate == self._manifest else None

    def _claim_request(self) -> bool:
        """Atomically rename the sole published request into processing state."""

        if self.processing_path.exists():
            return False
        try:
            os.rename(self.request_path, self.processing_path)
        except (FileNotFoundError, FileExistsError, OSError):
            return False
        return True

    async def process_once(self) -> bool:
        """Claim, validate, and process at most one published file request."""

        if self._closed or not self._claim_request():
            return False
        receipt = FileActivationReceipt(ActivationReason.INVALID_REQUEST)
        consumed = False
        replay = False
        try:
            request = self._decode_request(self.processing_path.read_bytes())
            self.receipt_path = self.runtime_dir / (
                "receipts/"
                + hashlib.sha256(request.request_id.encode("utf-8")).hexdigest()
                + ".json"
            )
            self._terminal_request_hash = self.receipt_path.stem
            if self.receipt_path.exists():
                # An identical request already has an immutable terminal result.
                # Preserve that receipt and retain this replay only as an audit.
                replay = True
            elif not self._matches_manifest(request):
                receipt = FileActivationReceipt(ActivationReason.BINDING_MISMATCH)
            else:
                result = await self.service.activate_file(request, self._manifest)
                receipt = FileActivationReceipt(
                    result.reason,
                    result.state.value if result.state is not None else "",
                    result.delivery_result.status.value
                    if result.delivery_result
                    else "",
                )
                consumed = result.reason is ActivationReason.ACCEPTED
        except (FileActivationRequestError, OSError):
            receipt = FileActivationReceipt(ActivationReason.INVALID_REQUEST)
        finally:
            self.receipts_dir.mkdir(parents=True, exist_ok=True)
            self.requests_dir.mkdir(parents=True, exist_ok=True)
            if not replay:
                self._write_receipt_exclusive(self.receipt_path, receipt.as_dict())
            request_hash = self.receipt_path.stem
            suffix = (
                f"replay-rejected.{secrets.token_hex(8)}"
                if replay
                else ("consumed" if consumed else "rejected")
            )
            destination = self.requests_dir / f"{request_hash}.{suffix}.json"
            os.replace(self.processing_path, destination)
        return True

    async def _run(self) -> None:
        """Poll one local directory without blocking Lifecycle initialization."""

        while not self._closed:
            await self.process_once()
            await asyncio.sleep(POLL_INTERVAL_SECONDS)

    async def close(self) -> None:
        """Disable polling and invalidate only current transient activation files."""

        self._closed = True
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        for path in (
            self.ready_path,
            self.request_path,
            self.request_tmp_path,
            self.processing_path,
        ):
            try:
                path.unlink()
            except FileNotFoundError:
                pass
        self._manifest = None
