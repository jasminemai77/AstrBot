from types import SimpleNamespace

import pytest

from astrbot.core.message.components import Image, Plain
from astrbot.core.message.message_event_result import MessageChain
from astrbot.core.star.presentation import (
    LegacyResultAdapter,
    PluginResultContractConflict,
    PluginResultContractError,
    PresentationResult,
)


class _Event:
    def __init__(self, chain):
        self.result = SimpleNamespace(chain=list(chain))
        self.tracked: list[str] = []

    def get_result(self):
        return self.result

    def set_result(self, result):
        self.result = result

    def track_temporary_local_file(self, path):
        self.tracked.append(path)


@pytest.mark.parametrize(
    ("returned", "expected"),
    [
        ("text", [Plain("text")]),
        (Plain("component"), [Plain("component")]),
        ([Plain("list")], [Plain("list")]),
        (MessageChain([Plain("chain")]), [Plain("chain")]),
    ],
)
def test_legacy_result_adapter_normalizes_values(returned, expected) -> None:
    event = _Event([Plain("before")])
    snapshot = LegacyResultAdapter.capture(event)

    normalized = LegacyResultAdapter.normalize(
        event, snapshot, returned, source_plugin_id="plugin/reply-card"
    )

    assert normalized.presentation.chain.chain == expected


def test_legacy_result_adapter_passes_presentation_result() -> None:
    event = _Event([Plain("before")])
    snapshot = LegacyResultAdapter.capture(event)
    expected = PresentationResult(
        chain=MessageChain([Plain("result")]),
        response_kind="PLAIN",
        source_plugin_id="plugin/reply-card",
        renderer_attempted=True,
        renderer_succeeded=False,
        fallback_used=True,
    )

    normalized = LegacyResultAdapter.normalize(
        event, snapshot, expected, source_plugin_id="ignored"
    )

    assert normalized.presentation is expected


def test_legacy_result_adapter_normalizes_event_mutation() -> None:
    event = _Event([Plain("before")])
    snapshot = LegacyResultAdapter.capture(event)
    event.result.chain = [Image.fromFileSystem("C:/tmp/card.png")]

    normalized = LegacyResultAdapter.normalize(
        event, snapshot, None, source_plugin_id="plugin/reply-card"
    )

    assert normalized.normalized_from == "EVENT_MUTATION"
    assert isinstance(normalized.presentation.chain.chain[0], Image)
    assert (
        normalized.presentation.temporary_resources[0].owner_plugin_id
        == "plugin/reply-card"
    )


def test_legacy_result_adapter_returns_no_transform_for_none_without_mutation() -> None:
    event = _Event([Plain("before")])
    snapshot = LegacyResultAdapter.capture(event)

    normalized = LegacyResultAdapter.normalize(
        event, snapshot, None, source_plugin_id="plugin/reply-card"
    )

    assert normalized.presentation.response_kind == "NO_TRANSFORM"


def test_legacy_result_adapter_rejects_return_mutation_conflict() -> None:
    event = _Event([Plain("before")])
    snapshot = LegacyResultAdapter.capture(event)
    event.result.chain = [Plain("mutated")]

    with pytest.raises(PluginResultContractConflict):
        LegacyResultAdapter.normalize(
            event, snapshot, "returned", source_plugin_id="plugin/reply-card"
        )


def test_legacy_result_adapter_rejects_unknown_value() -> None:
    event = _Event([Plain("before")])
    snapshot = LegacyResultAdapter.capture(event)

    with pytest.raises(PluginResultContractError):
        LegacyResultAdapter.normalize(
            event, snapshot, object(), source_plugin_id="plugin/reply-card"
        )
