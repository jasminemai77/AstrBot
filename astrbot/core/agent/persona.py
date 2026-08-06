"""Persona policy and social scene state for natural expression."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal


@dataclass(slots=True)
class CorePersona:
    """Fixed identity that must not be violated by any adaptation."""

    identity: str = "assistant"
    core_values: list[str] = field(default_factory=list)
    worldview: str = ""
    base_style: str = "casual"
    forbidden_behaviors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class RelationshipAdaptation:
    """Per-user adjustments derived from interaction history."""

    preferred_address: str = ""
    familiarity: float = 0.0
    humor_level: float = 0.3
    technical_depth: float = 0.5
    response_length: str = "medium"
    emotional_tone: str = "neutral"
    persona_intensity: float = 0.5

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SituationPolicy:
    """Scene-dependent expression rules."""

    scene: str = "casual_chat"
    clarity_priority: bool = False
    emotion_first: bool = False
    colloquial_ok: bool = True
    reduce_cute: bool = False
    tool_failure_honest: bool = True
    accuracy_priority: bool = False

    @classmethod
    def for_scene(cls, scene: str) -> SituationPolicy:
        """Return a situation policy for a known scene type."""
        policies = {
            "technical": cls(
                scene="technical", clarity_priority=True,
                colloquial_ok=False, reduce_cute=True,
            ),
            "user_low_mood": cls(
                scene="user_low_mood", emotion_first=True,
                clarity_priority=False,
            ),
            "group_chat": cls(
                scene="group_chat", colloquial_ok=True,
            ),
            "serious": cls(
                scene="serious", reduce_cute=True,
                colloquial_ok=False, clarity_priority=True,
            ),
            "tool_failure": cls(
                scene="tool_failure", tool_failure_honest=True,
                clarity_priority=True, reduce_cute=True,
            ),
            "high_risk": cls(
                scene="high_risk", accuracy_priority=True,
                clarity_priority=True, reduce_cute=True,
                colloquial_ok=False,
            ),
            "casual_chat": cls(scene="casual_chat"),
        }
        return policies.get(scene, cls(scene=scene))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class PersonaPolicy:
    """Combined persona policy for one request."""

    core: CorePersona = field(default_factory=CorePersona)
    relationship: RelationshipAdaptation = field(default_factory=RelationshipAdaptation)
    situation: SituationPolicy = field(default_factory=SituationPolicy)

    def to_dict(self) -> dict[str, Any]:
        return {
            "core": self.core.to_dict(),
            "relationship": self.relationship.to_dict(),
            "situation": self.situation.to_dict(),
        }


@dataclass(slots=True)
class StyleValidation:
    """Result of validating a response against persona policy."""

    matches_core: bool = True
    too_template_like: bool = False
    over_repeating: bool = False
    over_cute: bool = False
    relationship_mismatch: bool = False
    exposes_internals: bool = False
    sacrifices_accuracy: bool = False
    issues: list[str] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return not any([
            not self.matches_core,
            self.too_template_like,
            self.over_repeating,
            self.over_cute,
            self.relationship_mismatch,
            self.exposes_internals,
            self.sacrifices_accuracy,
        ])

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class StyleValidator:
    """Lightweight style checks that do not require a model call."""

    TEMPLATE_MARKERS = (
        "as an ai language model",
        "i hope this message finds you well",
        "please do not hesitate to",
        "if you have any further questions",
    )
    CUTE_OVERUSE_MARKERS = ("?", "nya", "desu", "~", "www")
    INTERNAL_MARKERS = (
        "tool_call", "evidence_store", "trace_id",
        "execution_policy", "PLAN_NOT_EXECUTED",
    )
    MAX_CATCHPHRASE_REPEATS = 2

    def validate(
        self,
        text: str,
        policy: PersonaPolicy,
        *,
        catchphrase_counts: dict[str, int] | None = None,
    ) -> StyleValidation:
        """Validate response text against persona policy."""
        result = StyleValidation()
        text_lower = text.lower()

        # Template detection
        for marker in self.TEMPLATE_MARKERS:
            if marker in text_lower:
                result.too_template_like = True
                result.issues.append(f"template-like: '{marker}'")

        # Cute overuse
        cute_count = sum(text_lower.count(m) for m in self.CUTE_OVERUSE_MARKERS)
        if policy.situation.reduce_cute and cute_count > 1:
            result.over_cute = True
            result.issues.append("over-cute in a serious scene")

        # Internal process exposure
        for marker in self.INTERNAL_MARKERS:
            if marker in text_lower:
                result.exposes_internals = True
                result.issues.append(f"exposes internal: '{marker}'")

        # Catchphrase repetition
        if catchphrase_counts:
            for phrase, count in catchphrase_counts.items():
                if count > self.MAX_CATCHPHRASE_REPEATS:
                    result.over_repeating = True
                    result.issues.append(f"over-repeating: '{phrase}' ({count}x)")

        # Accuracy vs persona trade-off check
        if policy.situation.accuracy_priority:
            unsure_markers = ("maybe", "perhaps", "i'm not sure", "??", "??", "???")
            if any(m in text_lower for m in unsure_markers) and policy.situation.accuracy_priority:
                result.sacrifices_accuracy = True
                result.issues.append("hedging language in accuracy-priority scene")

        return result


@dataclass(slots=True)
class SocialSceneState:
    """Current social context used to decide intervention and tone."""

    speaker: str = ""
    addressee: str = ""
    bot_is_addressed: bool = False
    topic: str = ""
    tone: str = "neutral"
    user_emotion: str = "neutral"
    group_mood: str = "neutral"
    intervention_score: float = 0.0

    @property
    def should_intervene(self) -> bool:
        """Whether the bot should speak in the current scene."""
        return self.bot_is_addressed or self.intervention_score > 0.7

    @property
    def response_tone(self) -> str:
        """Derive a suggested tone from the scene state."""
        if self.user_emotion in ("sad", "angry", "frustrated"):
            return "empathetic"
        if self.group_mood == "celebratory":
            return "upbeat"
        if self.tone == "serious":
            return "professional"
        return "casual"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
