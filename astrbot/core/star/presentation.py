"""Contracts for internal reply presentation extensions.

This module intentionally normalizes only explicit internal extension-point
calls. It does not alter the legacy hook pipeline or message delivery.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal

from astrbot.core.message.components import BaseMessageComponent, Image, Plain
from astrbot.core.message.message_event_result import MessageChain


class TemporaryResourceCleanupPolicy(StrEnum):
    """Cleanup lifecycle for a temporary presentation resource."""

    EVENT_FINALIZATION = "EVENT_FINALIZATION"


@dataclass(frozen=True)
class TemporaryResource:
    """A temporary resource owned by a presentation implementation.

    Args:
        path: Local resource path tracked by the event.
        owner_plugin_id: Stable plugin identifier that created the resource.
        cleanup_policy: Lifecycle that owns resource deletion.
    """

    path: str
    owner_plugin_id: str | None
    cleanup_policy: TemporaryResourceCleanupPolicy = (
        TemporaryResourceCleanupPolicy.EVENT_FINALIZATION
    )


@dataclass
class PresentationResult:
    """Normalized result returned by a reply-presentation extension.

    Args:
        chain: Final message chain to bind and send.
        response_kind: Presentation category selected by the implementation.
        source_plugin_id: Plugin that provided the implementation.
        renderer_attempted: Whether rendering was attempted.
        renderer_succeeded: Whether rendering produced the final presentation.
        fallback_used: Whether the original plain chain was retained.
        temporary_resources: Event-finalized local resources needed for delivery.
        metadata: Non-sensitive diagnostic metadata.
    """

    chain: MessageChain
    response_kind: Literal["PLAIN", "CARD_IMAGE", "NO_TRANSFORM"]
    source_plugin_id: str | None
    renderer_attempted: bool
    renderer_succeeded: bool
    fallback_used: bool
    temporary_resources: list[TemporaryResource] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PluginResultNormalizationResult:
    """Result of adapting a legacy extension return or event mutation.

    Args:
        presentation: Canonical presentation result.
        normalized_from: Contract form observed at the extension boundary.
    """

    presentation: PresentationResult
    normalized_from: str


class PluginResultContractError(TypeError):
    """Raised when an extension returns an unsupported presentation value."""


class PluginResultContractConflict(PluginResultContractError):
    """Raised when a return value conflicts with an event-chain mutation."""


@dataclass(frozen=True)
class _LegacyPresentationSnapshot:
    event_result: Any
    chain_identity: int | None
    chain_snapshot: tuple[BaseMessageComponent, ...]


class LegacyResultAdapter:
    """Adapt legacy presentation callbacks without changing legacy hooks."""

    @staticmethod
    def capture(event: Any) -> _LegacyPresentationSnapshot:
        """Capture the event result before a legacy extension is called.

        Args:
            event: Event holding the mutable legacy result.

        Returns:
            Snapshot used to detect an in-place chain transformation.
        """

        result = event.get_result()
        chain = list(getattr(result, "chain", []) or [])
        return _LegacyPresentationSnapshot(
            event_result=result,
            chain_identity=id(getattr(result, "chain", None)) if result else None,
            chain_snapshot=tuple(chain),
        )

    @staticmethod
    def restore(event: Any, snapshot: _LegacyPresentationSnapshot) -> None:
        """Restore the original event result after a contract failure.

        Args:
            event: Event mutated by a failed extension call.
            snapshot: State captured before invocation.
        """

        if snapshot.event_result is None:
            event.set_result(None)
            return
        snapshot.event_result.chain = list(snapshot.chain_snapshot)
        event.set_result(snapshot.event_result)

    @staticmethod
    def normalize(
        event: Any,
        snapshot: _LegacyPresentationSnapshot,
        returned: Any,
        *,
        source_plugin_id: str | None,
        renderer_attempted: bool = True,
    ) -> PluginResultNormalizationResult:
        """Normalize a return value or legacy event-chain mutation.

        Args:
            event: Event after extension execution.
            snapshot: Event state captured before execution.
            returned: Value returned by the extension.
            source_plugin_id: Implementation owner for diagnostics/resources.
            renderer_attempted: Whether the extension boundary was entered.

        Returns:
            Canonical result and the observed legacy contract form.

        Raises:
            PluginResultContractConflict: A return value conflicts with mutation.
            PluginResultContractError: The return is not supported.
        """

        after_result = event.get_result()
        after_chain = list(getattr(after_result, "chain", []) or [])
        mutated = (
            id(getattr(after_result, "chain", None)) != snapshot.chain_identity
            or tuple(after_chain) != snapshot.chain_snapshot
        )
        mutation_chain = MessageChain(chain=after_chain)
        if snapshot.event_result is not None:
            mutation_chain.use_t2i_ = getattr(snapshot.event_result, "use_t2i_", None)
            mutation_chain.use_markdown_ = getattr(
                snapshot.event_result, "use_markdown_", None
            )
            mutation_chain.type = getattr(snapshot.event_result, "type", None)

        if isinstance(returned, PresentationResult):
            normalized = returned
            normalized_from = "PRESENTATION_RESULT"
        elif isinstance(returned, MessageChain):
            normalized = LegacyResultAdapter._from_chain(
                returned, source_plugin_id, renderer_attempted
            )
            normalized_from = "MESSAGE_CHAIN"
        elif isinstance(returned, BaseMessageComponent):
            normalized = LegacyResultAdapter._from_chain(
                MessageChain([returned]), source_plugin_id, renderer_attempted
            )
            normalized_from = "COMPONENT"
        elif isinstance(returned, list) and all(
            isinstance(component, BaseMessageComponent) for component in returned
        ):
            normalized = LegacyResultAdapter._from_chain(
                MessageChain(list(returned)), source_plugin_id, renderer_attempted
            )
            normalized_from = "COMPONENT_LIST"
        elif isinstance(returned, str):
            normalized = LegacyResultAdapter._from_chain(
                MessageChain([Plain(returned)]), source_plugin_id, renderer_attempted
            )
            normalized_from = "STRING"
        elif returned is None and mutated:
            normalized = LegacyResultAdapter._from_chain(
                mutation_chain, source_plugin_id, renderer_attempted
            )
            normalized_from = "EVENT_MUTATION"
        elif returned is None:
            normalized = PresentationResult(
                chain=MessageChain(list(snapshot.chain_snapshot)),
                response_kind="NO_TRANSFORM",
                source_plugin_id=source_plugin_id,
                renderer_attempted=renderer_attempted,
                renderer_succeeded=False,
                fallback_used=False,
            )
            return PluginResultNormalizationResult(normalized, "NO_TRANSFORM")
        else:
            raise PluginResultContractError(
                f"Unsupported presentation result type: {type(returned).__name__}"
            )

        if mutated and not LegacyResultAdapter._chains_equal(
            normalized.chain, mutation_chain
        ):
            raise PluginResultContractConflict(
                "Presentation return value conflicts with event.result.chain mutation"
            )
        LegacyResultAdapter._track_resources(event, normalized)
        return PluginResultNormalizationResult(normalized, normalized_from)

    @staticmethod
    def _from_chain(
        chain: MessageChain,
        source_plugin_id: str | None,
        renderer_attempted: bool,
    ) -> PresentationResult:
        image_present = any(isinstance(component, Image) for component in chain.chain)
        return PresentationResult(
            chain=chain,
            response_kind="CARD_IMAGE" if image_present else "PLAIN",
            source_plugin_id=source_plugin_id,
            renderer_attempted=renderer_attempted,
            renderer_succeeded=image_present,
            fallback_used=renderer_attempted and not image_present,
        )

    @staticmethod
    def _chains_equal(left: MessageChain, right: MessageChain) -> bool:
        return list(left.chain) == list(right.chain)

    @staticmethod
    def _track_resources(event: Any, presentation: PresentationResult) -> None:
        paths = {resource.path for resource in presentation.temporary_resources}
        for component in presentation.chain.chain:
            if isinstance(component, Image):
                path = str(getattr(component, "path", "") or "")
                if path and path not in paths:
                    presentation.temporary_resources.append(
                        TemporaryResource(path, presentation.source_plugin_id)
                    )
                    paths.add(path)
        track = getattr(event, "track_temporary_local_file", None)
        if callable(track):
            for resource in presentation.temporary_resources:
                if (
                    resource.cleanup_policy
                    == TemporaryResourceCleanupPolicy.EVENT_FINALIZATION
                ):
                    track(resource.path)
