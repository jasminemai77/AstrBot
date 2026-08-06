"""Focused contracts for canary provider bindings and LLM call roles."""

from __future__ import annotations

import pytest

from astrbot.core.agent.model_tier_policy import (
    DEEP_NATIVE_PROVIDER_ID,
    DEEP_TEXT_PROVIDER_ID,
    FAST_TEXT_PROVIDER_ID,
    STANDARD_NATIVE_PROVIDER_ID,
    STANDARD_TEXT_PROVIDER_ID,
    LLMCallRole,
    ModelTier,
    ProviderBindingResolver,
    ProviderMatrix,
    validate_llm_call_role,
)


def test_default_provider_matrix_has_the_five_exact_canary_bindings() -> None:
    """The startup defaults encode the approved provider matrix exactly."""

    matrix = ProviderMatrix()

    assert matrix.fast_text == "apinebula_gemini/gemini-2.5-flash"
    assert matrix.standard_text == "apinebula_gemini/gemini-3-flash"
    assert matrix.deep_text == "apinebula_gemini/gemini-3.5-flash"
    assert matrix.standard_native == "apinebula_gemini_native_search/gemini-3-flash"
    assert matrix.deep_native == "apinebula_gemini_native_search/gemini-3.5-flash"
    matrix.validate()


@pytest.mark.parametrize(
    ("matrix", "error"),
    [
        (
            ProviderMatrix(
                fast_text="",
            ),
            "PROVIDER_MATRIX_PROVIDER_MISSING",
        ),
        (
            ProviderMatrix(fast_text=STANDARD_TEXT_PROVIDER_ID),
            "PROVIDER_MATRIX_FAST_STANDARD_COLLISION",
        ),
        (
            ProviderMatrix(deep_text=STANDARD_TEXT_PROVIDER_ID),
            "PROVIDER_MATRIX_STANDARD_DEEP_COLLISION",
        ),
        (
            ProviderMatrix(deep_native=STANDARD_NATIVE_PROVIDER_ID),
            "PROVIDER_MATRIX_NATIVE_TIER_COLLISION",
        ),
    ],
)
def test_provider_matrix_rejects_each_required_collision(
    matrix: ProviderMatrix, error: str
) -> None:
    """Matrix validation reports each operationally meaningful collision."""

    with pytest.raises(ValueError, match=error):
        matrix.validate()


@pytest.mark.parametrize(
    ("route_kind", "tier", "expected"),
    [
        ("TEXT", ModelTier.FAST, FAST_TEXT_PROVIDER_ID),
        ("TEXT", ModelTier.STANDARD, STANDARD_TEXT_PROVIDER_ID),
        ("TEXT", ModelTier.DEEP, DEEP_TEXT_PROVIDER_ID),
        ("NATIVE_SEARCH", ModelTier.STANDARD, STANDARD_NATIVE_PROVIDER_ID),
        ("NATIVE_SEARCH", ModelTier.DEEP, DEEP_NATIVE_PROVIDER_ID),
    ],
)
def test_resolver_binds_each_route_tier_to_one_exact_provider(
    route_kind: str, tier: ModelTier, expected: str
) -> None:
    """Binding consumes only the resolved route/tier and never request text."""

    assert (
        ProviderBindingResolver.resolve(
            route_kind,
            tier,
            fast_text_provider=FAST_TEXT_PROVIDER_ID,
            standard_text_provider=STANDARD_TEXT_PROVIDER_ID,
            deep_text_provider=DEEP_TEXT_PROVIDER_ID,
            standard_native_provider=STANDARD_NATIVE_PROVIDER_ID,
            deep_native_provider=DEEP_NATIVE_PROVIDER_ID,
        )
        == expected
    )


@pytest.mark.parametrize(
    "role",
    [
        LLMCallRole.PRIMARY_REPLY,
        LLMCallRole.NATIVE_SEARCH,
        LLMCallRole.SEMANTIC_RESOLVER,
        LLMCallRole.SIDECAR_ANALYSIS,
        LLMCallRole.BACKGROUND,
    ],
)
def test_declared_call_roles_are_permitted_for_a_committed_plan(
    role: LLMCallRole,
) -> None:
    """An explicit, non-legacy role survives plan validation."""

    assert validate_llm_call_role(role, committed_plan=True) == (True, "")


def test_committed_plan_blocks_unclassified_legacy_call() -> None:
    """A committed event cannot permit an implicit legacy LLM request."""

    assert validate_llm_call_role(None, committed_plan=True) == (
        False,
        "ROUTE_PLAN_LEGACY_UNCLASSIFIED_BLOCKED",
    )


def test_sidecar_cannot_claim_the_primary_reply_role() -> None:
    """Sidecar analysis remains event-related but never user-reply authority."""

    assert validate_llm_call_role(
        LLMCallRole.SIDECAR_ANALYSIS,
        committed_plan=True,
        primary_reply=True,
    ) == (False, "ROUTE_PLAN_CALL_ROLE_MISMATCH")
