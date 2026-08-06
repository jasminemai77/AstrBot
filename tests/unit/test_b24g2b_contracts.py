"""B2.4g2b red contracts for action classification and transport failures.

These tests exercise the real policy and sender boundaries.  Only the final
terminal callable is replaced; the classifier and controlled transport remain
production objects.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from astrbot.core.operations.global_outbound_deny import (
    GLOBAL_OUTBOUND_DENY_ENV,
    GlobalOutboundDeniedError,
    GlobalOutboundDenyPolicy,
    OneBotActionCategory,
)
from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_internal_sender import (
    AiocqhttpInternalReplySender,
)
from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_platform_adapter import (
    AiocqhttpAdapter,
    _validate_onebot_response,
)


def test_pipeline_sender_requires_explicit_raw_transport() -> None:
    """Missing Pipeline transport is rejected during sender construction."""
    with pytest.raises(ValueError, match="Pipeline raw transport is required"):
        AiocqhttpInternalReplySender(object(), None)


@pytest.mark.parametrize(
    ("action", "category"),
    [
        ("send_group_msg", OneBotActionCategory.USER_VISIBLE),
        ("send_private_msg", OneBotActionCategory.USER_VISIBLE),
        ("send_msg", OneBotActionCategory.USER_VISIBLE),
        ("send_group_forward_msg", OneBotActionCategory.USER_VISIBLE),
        ("send_private_forward_msg", OneBotActionCategory.USER_VISIBLE),
        ("delete_msg", OneBotActionCategory.USER_VISIBLE_MUTATION),
        ("set_msg_emoji_like", OneBotActionCategory.USER_VISIBLE_MUTATION),
        ("get_group_info", OneBotActionCategory.READ_ONLY),
        ("get_group_member_list", OneBotActionCategory.READ_ONLY),
        ("get_status", OneBotActionCategory.READ_ONLY),
        ("heartbeat", OneBotActionCategory.TRANSPORT_INTERNAL),
    ],
)
def test_action_classification_uses_explicit_sets(
    action: str, category: OneBotActionCategory
) -> None:
    """Known actions are classified explicitly; prefix matching is insufficient."""
    assert GlobalOutboundDenyPolicy.classify(action) is category


@pytest.mark.asyncio
async def test_unknown_action_fails_closed_without_terminal_io(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unknown public Action is denied before the raw transport is touched."""
    monkeypatch.setenv(GLOBAL_OUTBOUND_DENY_ENV, "1")
    adapter = AiocqhttpAdapter.__new__(AiocqhttpAdapter)
    adapter.global_outbound_deny_policy = GlobalOutboundDenyPolicy()
    raw = AsyncMock(return_value={"status": "ok"})
    adapter._raw_onebot_api_call_action = raw

    with pytest.raises(GlobalOutboundDeniedError):
        # The final controlled boundary is intentionally real here.
        await adapter._guarded_onebot_transport_call_action(
            raw, "plugin_custom_action", secret="must-not-leak"
        )

    raw.assert_not_awaited()


@pytest.mark.parametrize(
    "response",
    [None, {}, {"status": "ok"}, {"status": "ok", "retcode": 1}, {"status": "failed", "retcode": 0}],
)
def test_malformed_onebot_response_fails_closed(response) -> None:
    """Malformed response envelopes never qualify as transport success."""
    with pytest.raises(RuntimeError, match="Malformed OneBot response"):
        _validate_onebot_response(response)


def test_valid_onebot_response_requires_consistent_status_and_retcode() -> None:
    """Valid success and failure envelopes preserve their original values."""
    assert _validate_onebot_response({"status": "ok", "retcode": 0})["status"] == "ok"
    assert _validate_onebot_response({"status": "failed", "retcode": 1})["status"] == "failed"
