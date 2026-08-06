"""Tests for redacted QQ canary artifacts."""

from scripts.qq_canary.redaction import has_secret, redact_text


def test_redaction_removes_credentials_query_and_full_account() -> None:
    """Credentials and raw account-looking values cannot reach artifacts."""
    source = "Authorization: Bearer topsecret token=abc https://x.test?a=b 123456789"
    redacted = redact_text(source)
    assert "topsecret" not in redacted
    assert "abc" not in redacted
    assert "123456789" not in redacted
    assert "<redacted-query>" in redacted
    assert not has_secret(redacted)
