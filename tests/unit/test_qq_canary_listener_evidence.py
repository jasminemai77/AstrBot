"""Tests for non-blocking Windows listener-diagnostic inconsistency."""

from scripts.qq_canary.listener_evidence import ListenerEvidence


def test_netstat_and_protocol_probe_override_empty_get_nettcpconnection() -> None:
    """A known Windows CIM gap cannot reject a proven local OneBot listener."""
    evidence = ListenerEvidence(True, False, True, True)
    assert evidence.passed
    assert evidence.get_net_tcp_status == "INCONSISTENT_NON_BLOCKING"


def test_netstat_without_tcp_connect_fails_listener() -> None:
    """A stale OS listener row is not sufficient without an active connection."""
    evidence = ListenerEvidence(True, False, False, False)
    assert not evidence.passed
    assert evidence.get_net_tcp_status == "FAIL"
