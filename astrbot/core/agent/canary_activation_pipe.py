"""Windows-local named-pipe boundary for the fixed Gate 3D activation schema.

No TCP, HTTP, WebSocket, adapter, OneBot, or platform operation is present in
this module.  The pipe is not started by import and must be explicitly enabled
by a future authorized runtime after a fresh preflight.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from astrbot.core.agent.canary_activation import (
    ActivationReason,
    CanaryActivationRequest,
    CanaryActivationService,
)

MAX_REQUEST_BYTES = 4096
PIPE_PREFIX = r"\\.\pipe\AstrBot-Gate3D-"
_REQUEST_FIELDS = frozenset(
    {
        "authorization_id",
        "nonce",
        "expires_at",
        "authorization_reference",
        "runtime_fingerprint",
        "source_fingerprint",
        "config_fingerprint",
        "target_alias",
        "target_last4",
        "message_safe_hash",
        "send_budget",
        "retry_budget",
        "timeout_seconds",
    }
)


class PipeRequestError(ValueError):
    """Raised for a malformed or non-fixed-schema local pipe request."""


def pipe_name(runtime_fingerprint: str) -> str:
    """Return a fixed local-only Windows named-pipe path.

    Args:
        runtime_fingerprint: Frozen runtime fingerprint used only as a pipe-name
            suffix; it is never accepted from a client as a routing choice.

    Returns:
        A local ``\\\\.\\pipe`` path with a bounded hexadecimal suffix.

    Raises:
        ValueError: If the runtime fingerprint is empty or unsafe.
    """

    normalized = str(runtime_fingerprint).strip().lower()
    if len(normalized) < 16 or any(
        char not in "0123456789abcdef" for char in normalized
    ):
        raise ValueError("runtime fingerprint must be hexadecimal")
    return f"{PIPE_PREFIX}{normalized[:32]}"


def decode_activation_request(payload: bytes) -> CanaryActivationRequest:
    """Decode only the frozen request schema and reject every extra field.

    Args:
        payload: One bounded UTF-8 JSON request from a local pipe client.

    Returns:
        The immutable fixed-schema activation request.

    Raises:
        PipeRequestError: If JSON, size, field names, or values are invalid.
    """

    if (
        not isinstance(payload, bytes)
        or not payload
        or len(payload) > MAX_REQUEST_BYTES
    ):
        raise PipeRequestError("request size is invalid")
    try:
        decoded: Any = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PipeRequestError("request JSON is invalid") from exc
    if not isinstance(decoded, dict) or set(decoded) != _REQUEST_FIELDS:
        raise PipeRequestError("request schema is invalid")
    try:
        return CanaryActivationRequest(
            authorization_id=decoded["authorization_id"],
            nonce=decoded["nonce"],
            expires_at=datetime.fromisoformat(decoded["expires_at"]),
            authorization_reference=decoded["authorization_reference"],
            runtime_fingerprint=decoded["runtime_fingerprint"],
            source_fingerprint=decoded["source_fingerprint"],
            config_fingerprint=decoded["config_fingerprint"],
            target_alias=decoded["target_alias"],
            target_last4=decoded["target_last4"],
            message_safe_hash=decoded["message_safe_hash"],
            send_budget=decoded["send_budget"],
            retry_budget=decoded["retry_budget"],
            timeout_seconds=decoded["timeout_seconds"],
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise PipeRequestError("request values are invalid") from exc


@dataclass(frozen=True, slots=True)
class LocalPipeResponse:
    """Minimal response that never returns sensitive authorization contents."""

    reason: ActivationReason
    delivery_status: str = ""

    def to_bytes(self) -> bytes:
        """Serialize the privacy-safe response for a local named-pipe client."""

        return json.dumps(
            {"delivery_status": self.delivery_status, "reason": self.reason.value},
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")


class CanaryActivationPipe:
    """One-request Windows named-pipe adapter around the activation service."""

    def __init__(
        self, service: CanaryActivationService, runtime_fingerprint: str
    ) -> None:
        self.service = service
        self.name = pipe_name(runtime_fingerprint)
        self._closed = False
        self._ready = False

    @property
    def ready(self) -> bool:
        """Report whether the local listener has created its pipe endpoint."""

        return self._ready and not self._closed

    def close(self) -> None:
        """Invalidate the local entrypoint before its owning lifecycle stops."""

        self._closed = True
        self._ready = False

    async def handle_payload(self, payload: bytes) -> LocalPipeResponse:
        """Validate a local payload without starting a listener or network service.

        Args:
            payload: Bounded bytes supplied by a local named-pipe server.

        Returns:
            A redacted status suitable for a local client.
        """

        if self._closed:
            return LocalPipeResponse(ActivationReason.DISABLED)
        try:
            request = decode_activation_request(payload)
        except PipeRequestError:
            return LocalPipeResponse(ActivationReason.INVALID_REQUEST)
        receipt = await self.service.activate(request)
        status = receipt.delivery_result.status.value if receipt.delivery_result else ""
        return LocalPipeResponse(receipt.reason, status)

    def serve_once(self) -> None:
        """Serve one request over an owner-only Windows named pipe, then close.

        This explicit method is intentionally not called by construction or
        import. It is unavailable off Windows and does not create TCP, HTTP, or
        WebSocket listeners.

        Raises:
            RuntimeError: If Windows local named-pipe primitives are unavailable.
        """

        if self._closed:
            return
        if os.name != "nt":
            raise RuntimeError("Windows local named pipes are required")
        self._serve_once_windows()

    def _serve_once_windows(self) -> None:
        """Use Win32 owner-only ACLs and serve a single bounded message.

        The security descriptor grants generic access solely to the pipe owner,
        which is the current local user or runtime service account. Remote pipe
        clients are rejected by the native pipe mode.
        """

        import ctypes
        from ctypes import wintypes

        class SecurityAttributes(ctypes.Structure):
            _fields_ = [
                ("nLength", wintypes.DWORD),
                ("lpSecurityDescriptor", wintypes.LPVOID),
                ("bInheritHandle", wintypes.BOOL),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        create_security_descriptor = (
            advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW
        )
        create_security_descriptor.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.LPVOID),
            ctypes.POINTER(wintypes.DWORD),
        ]
        create_security_descriptor.restype = wintypes.BOOL
        descriptor = wintypes.LPVOID()
        if not create_security_descriptor(
            "D:P(A;;GA;;;OW)", 1, ctypes.byref(descriptor), None
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        attributes = SecurityAttributes(
            ctypes.sizeof(SecurityAttributes), descriptor, False
        )
        invalid_handle = wintypes.HANDLE(-1).value
        handle = invalid_handle
        try:
            # PIPE_REJECT_REMOTE_CLIENTS enforces local machine access in addition
            # to the owner-only DACL. No TCP or HTTP endpoint is created.
            handle = kernel32.CreateNamedPipeW(
                self.name,
                0x00000003,
                0x00000004 | 0x00000002 | 0x00000001 | 0x00000008,
                1,
                MAX_REQUEST_BYTES,
                MAX_REQUEST_BYTES,
                15000,
                ctypes.byref(attributes),
            )
            if handle == invalid_handle:
                raise ctypes.WinError(ctypes.get_last_error())
            self._ready = True
            while not self._closed:
                connected = kernel32.ConnectNamedPipe(handle, None)
                if connected or ctypes.get_last_error() == 535:
                    break
                if ctypes.get_last_error() != 536:
                    raise ctypes.WinError(ctypes.get_last_error())
                time.sleep(0.05)
            if self._closed:
                return
            buffer = ctypes.create_string_buffer(MAX_REQUEST_BYTES + 1)
            read = wintypes.DWORD()
            while not self._closed:
                if kernel32.ReadFile(
                    handle, buffer, MAX_REQUEST_BYTES + 1, ctypes.byref(read), None
                ):
                    break
                if ctypes.get_last_error() != 232:
                    raise ctypes.WinError(ctypes.get_last_error())
                time.sleep(0.05)
            if self._closed:
                return
            response = asyncio.run(
                self.handle_payload(buffer.raw[: read.value])
            ).to_bytes()
            written = wintypes.DWORD()
            if not kernel32.WriteFile(
                handle, response, len(response), ctypes.byref(written), None
            ):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            self._ready = False
            if handle != invalid_handle:
                kernel32.FlushFileBuffers(handle)
                kernel32.DisconnectNamedPipe(handle)
                kernel32.CloseHandle(handle)
            kernel32.LocalFree(descriptor)
