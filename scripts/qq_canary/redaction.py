"""Redaction utilities used before any canary artifact is written."""

from __future__ import annotations

import hashlib
import re
from urllib.parse import urlsplit, urlunsplit

_AUTHORIZATION_PATTERN = re.compile(
    r"(?i)(authorization\s*[:=]\s*)(?:bearer\s+)?([^\s,]+)"
)
_BEARER_PATTERN = re.compile(r"(?i)(bearer\s+)([^\s,]+)")
_TOKEN_PATTERN = re.compile(r"(?i)(access_token|token)\s*([:=])\s*([^\s,&]+)")
_QQ_PATTERN = re.compile(r"(?<!\d)\d{5,12}(?!\d)")


def stable_hash(value: object) -> str:
    """Return a short non-reversible identifier for an operational value.

    Args:
        value: The value that must not be emitted verbatim.

    Returns:
        A fixed-length SHA-256 prefix.
    """
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()[:16]


def mask_account(value: object) -> str:
    """Mask a QQ identifier while retaining only its final four digits.

    Args:
        value: Account identifier to redact.

    Returns:
        A masked account marker.
    """
    text = str(value).strip()
    return f"qq:***{text[-4:]}#{stable_hash(text)}" if text else "qq:<empty>"


def redact_text(value: object) -> str:
    """Redact credentials, query strings, and account-looking numeric values.

    Args:
        value: Text intended for an artifact or terminal output.

    Returns:
        Safe text with sensitive values replaced.
    """
    text = str(value)
    text = _AUTHORIZATION_PATTERN.sub(r"\1<redacted>", text)
    text = _BEARER_PATTERN.sub(r"\1<redacted>", text)
    text = _TOKEN_PATTERN.sub(r"\1\2<redacted>", text)
    text = re.sub(r"(https?://[^\s?]+)\?[^\s]+", r"\1?<redacted-query>", text)
    return _QQ_PATTERN.sub(lambda match: mask_account(match.group(0)), text)


def redact_url(url: str) -> str:
    """Remove URL query and fragment data before reporting an endpoint.

    Args:
        url: Endpoint URL.

    Returns:
        URL without credentials, query parameters, or fragments.
    """
    parsed = urlsplit(url)
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))


def has_secret(value: object) -> bool:
    """Return whether text appears to contain an unredacted credential.

    Args:
        value: Candidate artifact contents.

    Returns:
        ``True`` when a sensitive marker remains visible.
    """
    text = str(value)
    for pattern in (_AUTHORIZATION_PATTERN, _BEARER_PATTERN, _TOKEN_PATTERN):
        match = pattern.search(text)
        if match is not None and "<redacted>" not in match.group(0):
            return True
    return False
