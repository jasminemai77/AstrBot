"""Read-only deployment readiness checks that permanently retain NO_GO."""

from __future__ import annotations

from dataclasses import dataclass

from .runtime_health import RuntimeHealthSnapshot


@dataclass(frozen=True, slots=True)
class DeploymentReadiness:
    """Redacted readiness result that cannot authorize deployment."""

    ready_for_deployment: bool
    deployment_status: str
    blockers: tuple[str, ...]


class DeploymentReadinessChecker:
    """Evaluate a snapshot without mutating runtime, mode, or deployment state."""

    def check(self, snapshot: RuntimeHealthSnapshot) -> DeploymentReadiness:
        """Return NO_GO with explicit operational blockers.

        Args:
            snapshot: Read-only runtime observations.

        Returns:
            A result that always keeps deployment in ``DEPLOYMENT_NO_GO``.
        """

        blockers = ["DEPLOYMENT_NOT_AUTHORIZED"]
        if snapshot.runtime_mode != "SHADOW":
            blockers.append("MODE_NOT_SHADOW")
        if snapshot.runtime_instance_count != 1:
            blockers.append("RUNTIME_INSTANCE_COUNT_INVALID")
        if snapshot.listener_6199_count != 1:
            blockers.append("LISTENER_6199_COUNT_INVALID")
        if not snapshot.onebot_connected:
            blockers.append("ONEBOT_NOT_CONNECTED")
        if snapshot.platform_instance_count != 1:
            blockers.append("PLATFORM_INSTANCE_COUNT_INVALID")
        if not snapshot.sender_binding_ready:
            blockers.append("SENDER_BINDING_NOT_READY")
        if snapshot.file_transport_worker_state != "READY":
            blockers.append("FILE_TRANSPORT_NOT_READY")
        if snapshot.ready_manifest_state != "READY":
            blockers.append("READY_MANIFEST_NOT_READY")
        if snapshot.authorization_state != "DISARMED":
            blockers.append("AUTHORIZATION_NOT_DISARMED")
        if snapshot.active_request_count:
            blockers.append("ACTIVE_REQUEST")
        if snapshot.claimed_without_terminal_count:
            blockers.append("CLAIMED_WITHOUT_TERMINAL")
        if snapshot.unexpected_outbound_count:
            blockers.append("UNEXPECTED_OUTBOUND")
        if not snapshot.acl_safe:
            blockers.append("ACL_UNSAFE")
        return DeploymentReadiness(False, "DEPLOYMENT_NO_GO", tuple(blockers))
