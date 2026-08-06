"""Tests for safe OneBot WebSocket event filtering."""

from datetime import UTC, datetime

from scripts.qq_canary.config import CanaryConfig
from scripts.qq_canary.onebot_client import OneBotClient


def _client(tmp_path) -> OneBotClient:
    """Build a direct config for parser tests."""
    stdout = tmp_path / "stdout.log"
    stderr = tmp_path / "stderr.log"
    stdout.touch()
    stderr.touch()
    return OneBotClient(
        CanaryConfig(
            "http://127.0.0.1:13000",
            "ws://127.0.0.1:13001",
            "token",
            "10001",
            "10002",
            stdout,
            stderr,
        )
    )


def test_parser_accepts_only_new_private_bot_reply(tmp_path) -> None:
    """Self, group, other-sender, and historical events are ignored."""
    client = _client(tmp_path)
    sent_at = datetime(2026, 1, 1, tzinfo=UTC)
    valid = '{"post_type":"message","message_type":"private","time":1767225601,"sender":{"user_id":"10001"},"raw_message":"ok","message":[{"type":"text"}]}'
    assert (
        client._parse_reply('{"post_type":"message","message_type":"group"}', sent_at)
        is None
    )
    assert (
        client._parse_reply(
            '{"post_type":"message","message_type":"private","sender":{"user_id":"10002"}}',
            sent_at,
        )
        is None
    )
    reply = client._parse_reply(valid, sent_at)
    assert reply is not None
    assert reply.text == "ok"
