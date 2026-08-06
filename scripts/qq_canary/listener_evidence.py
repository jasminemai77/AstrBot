"""Local listener evidence that tolerates incomplete Windows CIM visibility."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ListenerEvidence:
    """Independent system and protocol observations for one local port."""

    netstat: bool
    get_net_tcp_connection: bool | None
    tcp_connect: bool
    protocol_probe: bool

    @property
    def get_net_tcp_status(self) -> str:
        """Classify supplementary Windows TCP cmdlet output.

        Returns:
            ``PASS``, ``FAIL``, or non-blocking inconsistency status.
        """
        if self.get_net_tcp_connection is True:
            return "PASS"
        if self.get_net_tcp_connection is None:
            return "NOT_AVAILABLE"
        if self.netstat and self.tcp_connect and self.protocol_probe:
            return "INCONSISTENT_NON_BLOCKING"
        return "FAIL"

    @property
    def passed(self) -> bool:
        """Return whether OS and active protocol evidence both support the port.

        Returns:
            ``True`` when at least one OS source and active probes succeed.
        """
        return (self.netstat or self.get_net_tcp_connection is True) and (
            self.tcp_connect and self.protocol_probe
        )
