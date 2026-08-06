"""Single fail-closed runtime-mode authority for internal operations."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

_LIMITED_CAMPAIGN_CAPABILITY = object()


def _limited_campaign_capability() -> object:
    """Return the private capability required for a future campaign transition."""

    return _LIMITED_CAMPAIGN_CAPABILITY


class OperationalMode(StrEnum):
    """All declared operational modes; only non-outbound modes are usable now."""

    DISABLED = "DISABLED"
    SHADOW = "SHADOW"
    CANARY_ARMED = "CANARY_ARMED"
    LIMITED_PRODUCTION = "LIMITED_PRODUCTION"
    PRODUCTION = "PRODUCTION"
    DRAINING = "DRAINING"


@dataclass(frozen=True, slots=True)
class OutboundDecision:
    """Redacted pre-platform decision returned by the sole mode authority."""

    allowed: bool
    reason: str
    mode: OperationalMode


class OperationalModeController:
    """Centralize mode transitions and deny every outbound in Gate 4A.

    The controller deliberately exposes no transition into CANARY_ARMED or
    PRODUCTION. Those modes remain declarations for future separately authorized
    work rather than runtime capabilities.
    """

    def __init__(self, mode: OperationalMode = OperationalMode.SHADOW) -> None:
        self._mode = OperationalMode(mode)
        if self._mode not in {
            OperationalMode.DISABLED,
            OperationalMode.SHADOW,
            OperationalMode.DRAINING,
        }:
            raise ValueError("Gate 4A permits only non-outbound modes")

    @property
    def mode(self) -> OperationalMode:
        """Return the current authoritative runtime mode."""

        return self._mode

    def transition(self, mode: OperationalMode) -> OperationalMode:
        """Apply a safe internal mode transition.

        Args:
            mode: Target operational mode.

        Returns:
            The resulting non-outbound mode.

        Raises:
            PermissionError: If a future outbound-capable mode is requested.
        """

        target = OperationalMode(mode)
        if target in {
            OperationalMode.CANARY_ARMED,
            OperationalMode.LIMITED_PRODUCTION,
            OperationalMode.PRODUCTION,
        }:
            raise PermissionError("outbound-capable mode is not authorized")
        self._mode = target
        return self._mode

    def authorize_outbound(self) -> OutboundDecision:
        """Allow only coordinator-entered limited production at the boundary."""

        allowed = self._mode is OperationalMode.LIMITED_PRODUCTION
        reason = (
            "ALLOWED_LIMITED_PRODUCTION" if allowed else f"DENIED_{self._mode.value}"
        )
        return OutboundDecision(allowed, reason, self._mode)

    def _enter_limited_production(self, capability: object) -> OperationalMode:
        """Enter limited production only through the private campaign owner.

        Args:
            capability: Private capability issued to the campaign coordinator.

        Returns:
            The controlled limited-production mode.

        Raises:
            PermissionError: If the call does not originate from the coordinator.
        """

        if capability is not _LIMITED_CAMPAIGN_CAPABILITY:
            raise PermissionError("limited production requires campaign authority")
        if self._mode is not OperationalMode.SHADOW:
            raise PermissionError("limited production can begin only from shadow")
        self._mode = OperationalMode.LIMITED_PRODUCTION
        return self._mode


_DEFAULT_CONTROLLER = OperationalModeController()


def get_operational_mode_controller() -> OperationalModeController:
    """Return the process-local sole Gate 4A operations authority."""

    return _DEFAULT_CONTROLLER
