"""Read-only Gate 4A runtime health snapshots."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RuntimeHealthSnapshot:
    """Redacted immutable runtime health used by deployment readiness checks."""

    runtime_mode: str
    deployment_status: str
    runtime_instance_count: int
    listener_6199_count: int
    onebot_connected: bool
    platform_instance_count: int
    sender_binding_ready: bool
    file_transport_worker_state: str
    ready_manifest_state: str
    authorization_state: str
    active_request_count: int
    claimed_without_terminal_count: int
    unexpected_outbound_count: int
    acl_safe: bool
