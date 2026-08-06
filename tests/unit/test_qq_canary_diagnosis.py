"""Tests for deterministic first-failure classification."""

from scripts.qq_canary.diagnosis import diagnose
from scripts.qq_canary.models import AssertionResult, Status


def test_diagnosis_uses_global_failure_order() -> None:
    """Identity mismatch precedes any later exact-text contract violation."""
    result = diagnose(
        [
            AssertionResult(
                "exact", Status.FAIL, "x", "y", failure_boundary="EXACT_TEXT_VIOLATION"
            ),
            AssertionResult(
                "identity", Status.FAIL, "x", "y", failure_boundary="IDENTITY_MISMATCH"
            ),
        ]
    )
    assert result.first_failure_boundary == "IDENTITY_MISMATCH"
    assert result.secondary_failures == ["EXACT_TEXT_VIOLATION"]
