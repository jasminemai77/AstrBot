"""Deterministic model-tier selection for the scoped APINebula canary."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

FAST_TEXT_PROVIDER_ID = "apinebula_gemini/gemini-2.5-flash"
STANDARD_TEXT_PROVIDER_ID = "apinebula_gemini/gemini-3-flash"
DEEP_TEXT_PROVIDER_ID = "apinebula_gemini/gemini-3.5-flash"
STANDARD_NATIVE_PROVIDER_ID = "apinebula_gemini_native_search/gemini-3-flash"
DEEP_NATIVE_PROVIDER_ID = "apinebula_gemini_native_search/gemini-3.5-flash"


class ModelTier(StrEnum):
    """Stable provider tier names used by the control plane."""

    FAST = "FAST"
    STANDARD = "STANDARD"
    DEEP = "DEEP"


class LLMCallRole(StrEnum):
    """Explicit purpose assigned to an event-associated LLM call."""

    PRIMARY_REPLY = "PRIMARY_REPLY"
    NATIVE_SEARCH = "NATIVE_SEARCH"
    SEMANTIC_RESOLVER = "SEMANTIC_RESOLVER"
    SIDECAR_ANALYSIS = "SIDECAR_ANALYSIS"
    BACKGROUND = "BACKGROUND"
    LEGACY_UNCLASSIFIED = "LEGACY_UNCLASSIFIED"


@dataclass(frozen=True)
class ProviderMatrix:
    """The five explicit providers allowed for the scoped canary bindings."""

    fast_text: str = FAST_TEXT_PROVIDER_ID
    standard_text: str = STANDARD_TEXT_PROVIDER_ID
    deep_text: str = DEEP_TEXT_PROVIDER_ID
    standard_native: str = STANDARD_NATIVE_PROVIDER_ID
    deep_native: str = DEEP_NATIVE_PROVIDER_ID

    def validate(self) -> None:
        """Reject missing or collapsed tier bindings at startup.

        Raises:
            ValueError: If a provider is missing or a required tier pair collides.
        """

        bindings = {
            "FAST_TEXT": self.fast_text,
            "STANDARD_TEXT": self.standard_text,
            "DEEP_TEXT": self.deep_text,
            "STANDARD_NATIVE": self.standard_native,
            "DEEP_NATIVE": self.deep_native,
        }
        if any(not provider_id.strip() for provider_id in bindings.values()):
            raise ValueError("PROVIDER_MATRIX_PROVIDER_MISSING")
        if self.fast_text == self.standard_text:
            raise ValueError("PROVIDER_MATRIX_FAST_STANDARD_COLLISION")
        if self.standard_text == self.deep_text:
            raise ValueError("PROVIDER_MATRIX_STANDARD_DEEP_COLLISION")
        if self.standard_native == self.deep_native:
            raise ValueError("PROVIDER_MATRIX_NATIVE_TIER_COLLISION")


def validate_llm_call_role(
    call_role: LLMCallRole | str | None,
    *,
    committed_plan: bool,
    primary_reply: bool = False,
) -> tuple[bool, str]:
    """Validate a call role without assigning route or provider authority.

    Args:
        call_role: Explicit role supplied by the caller.
        committed_plan: Whether this event already has a route execution plan.
        primary_reply: Whether the call is attempting to produce the user reply.

    Returns:
        A success flag and a stable rejection code when invalid.
    """

    if call_role is None:
        role = LLMCallRole.LEGACY_UNCLASSIFIED
    else:
        try:
            role = LLMCallRole(call_role)
        except ValueError:
            return False, "ROUTE_PLAN_CALL_ROLE_INVALID"
    if committed_plan and role is LLMCallRole.LEGACY_UNCLASSIFIED:
        return False, "ROUTE_PLAN_LEGACY_UNCLASSIFIED_BLOCKED"
    if role is LLMCallRole.SIDECAR_ANALYSIS and primary_reply:
        return False, "ROUTE_PLAN_CALL_ROLE_MISMATCH"
    return True, ""


@dataclass(frozen=True)
class ModelTierDecision:
    """A deterministic provider tier choice with no retry or escalation role."""

    tier: ModelTier
    reason: str


class ModelTierPolicy:
    """Select a tier only from explicit, local request attributes."""

    @staticmethod
    def decide(
        *,
        route_kind: str,
        background_task: bool,
        explicit_depth_request: bool,
        code_or_architecture_intent: bool,
        multi_source_strict_requirement: bool,
        estimated_context_size: int,
        strict_structured_output: bool,
    ) -> ModelTierDecision:
        """Choose one tier without a model call or failure-driven fallback.

        Args:
            route_kind: TEXT, NATIVE_SEARCH, or another classified route kind.
            background_task: Whether the request is a simple background task.
            explicit_depth_request: Whether the requester explicitly asks for depth.
            code_or_architecture_intent: Whether deterministic intent flags code/design work.
            multi_source_strict_requirement: Whether strict multi-source analysis is required.
            estimated_context_size: Local character estimate for supplied context.
            strict_structured_output: Whether a strict structured output is requested.

        Returns:
            The single selected tier and its stable reason.
        """

        if background_task:
            return ModelTierDecision(ModelTier.FAST, "BACKGROUND_TASK")
        if (
            explicit_depth_request
            or code_or_architecture_intent
            or multi_source_strict_requirement
            or estimated_context_size >= 12000
            or strict_structured_output
        ):
            return ModelTierDecision(ModelTier.DEEP, "DETERMINISTIC_DEEP_SIGNAL")
        return ModelTierDecision(ModelTier.STANDARD, f"DEFAULT_{route_kind or 'TEXT'}")

    @classmethod
    def evaluate(
        cls,
        intent: Any,
        route_kind: str,
        **signals: Any,
    ) -> ModelTierDecision:
        """Evaluate model depth only after a route has already been fixed.

        Args:
            intent: Canonical intent frame retained for audit correlation.
            route_kind: Previously resolved execution route.
            **signals: Deterministic depth signals, never a route decision.

        Returns:
            The one tier authorized for the committed route.
        """

        del intent
        if route_kind == "CAPABILITY_QUERY":
            return ModelTierDecision(ModelTier.STANDARD, "CAPABILITY_QUERY_STANDARD")
        return cls.decide(route_kind=route_kind, **signals)


class ProviderBindingResolver:
    """Bind an already-selected route and tier to exactly one provider."""

    @staticmethod
    def resolve(
        route_kind: str,
        tier: ModelTier,
        *,
        fast_text_provider: str,
        standard_text_provider: str,
        deep_text_provider: str,
        standard_native_provider: str,
        deep_native_provider: str,
    ) -> str:
        """Return the configured provider without evaluating user text.

        Args:
            route_kind: Committed route kind.
            tier: Tier already selected by ``ModelTierPolicy``.
            fast_text_provider: Bound FAST text provider.
            standard_text_provider: Bound STANDARD text provider.
            deep_text_provider: Bound DEEP text provider.
            standard_native_provider: Bound STANDARD native-search provider.
            deep_native_provider: Bound DEEP native-search provider.

        Returns:
            The single provider ID for this execution plan.
        """

        if route_kind == "NATIVE_SEARCH":
            return (
                deep_native_provider
                if tier is ModelTier.DEEP
                else standard_native_provider
            )
        return {
            ModelTier.FAST: fast_text_provider,
            ModelTier.STANDARD: standard_text_provider,
            ModelTier.DEEP: deep_text_provider,
        }[tier]

    @staticmethod
    def assert_distinct_matrix(
        *,
        fast_text_provider: str,
        standard_text_provider: str,
        deep_text_provider: str,
        standard_native_provider: str,
        deep_native_provider: str,
    ) -> None:
        """Reject a startup/provider configuration that collapses tier bindings.

        Args:
            fast_text_provider: FAST text provider ID.
            standard_text_provider: STANDARD text provider ID.
            deep_text_provider: DEEP text provider ID.
            standard_native_provider: STANDARD native provider ID.
            deep_native_provider: DEEP native provider ID.

        Raises:
            ValueError: If a required provider is missing or a distinct tier shares an ID.
        """

        ProviderMatrix(
            fast_text=fast_text_provider,
            standard_text=standard_text_provider,
            deep_text=deep_text_provider,
            standard_native=standard_native_provider,
            deep_native=deep_native_provider,
        ).validate()
