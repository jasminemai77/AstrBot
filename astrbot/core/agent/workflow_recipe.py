"""Workflow recipes for high-frequency, predictable Agent tasks."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(slots=True)
class WorkflowRecipe:
    """A pre-defined execution template for a common intent.

    Recipes replace unbounded ReAct loops for high-frequency, predictable
    tasks. The executor follows the recipe steps in order, applying the
    completion conditions after each step. Complex or fuzzy requests that
    do not match any recipe fall through to the bounded Planner.
    """

    recipe_id: str = ""
    name: str = ""
    intent: str = ""
    description: str = ""
    capability_sequence: list[str] = field(default_factory=list)
    completion_conditions: dict[str, Any] = field(default_factory=dict)
    max_steps: int = 2
    max_tool_calls: int = 2
    max_fallback: int = 1
    max_tokens: int = 8000
    risk_level: str = "R2"
    timeout_seconds: float = 60.0

    @property
    def is_bounded(self) -> bool:
        """Whether the recipe has explicit completion conditions."""
        return bool(self.completion_conditions)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class RecipeCatalog:
    """Registry of standard workflow recipes derived from capability catalog."""

    def __init__(self) -> None:
        self._recipes: dict[str, WorkflowRecipe] = {}
        self._register_defaults()

    def _register_defaults(self) -> None:
        defaults = [
            WorkflowRecipe(
                recipe_id="realtime_query",
                name="Real-time Query",
                intent="realtime.query",
                description="Weather, gold price, stock, exchange rate lookups.",
                capability_sequence=["web_search"],
                completion_conditions={"requires_evidence": ["fresh_web"]},
                max_steps=2, max_tool_calls=1, risk_level="R2",
                timeout_seconds=30.0,
            ),
            WorkflowRecipe(
                recipe_id="web_search",
                name="Web Search",
                intent="web.search",
                description="General web search with evidence requirement.",
                capability_sequence=["web_search"],
                completion_conditions={"requires_evidence": ["fresh_web"]},
                max_steps=3, max_tool_calls=2, risk_level="R2",
                timeout_seconds=45.0,
            ),
            WorkflowRecipe(
                recipe_id="image_analysis",
                name="Image Analysis",
                intent="image.analyze",
                description="Understand and describe image content.",
                capability_sequence=["vision"],
                completion_conditions={"requires_evidence": ["image"]},
                max_steps=2, max_tool_calls=1, risk_level="R1",
                timeout_seconds=60.0,
            ),
            WorkflowRecipe(
                recipe_id="media_search",
                name="Media Search & Send",
                intent="media.search",
                description="Search and deliver music, images, or video.",
                capability_sequence=["web_search", "direct_send"],
                completion_conditions={"tool_required": True, "delivery_required": True},
                max_steps=3, max_tool_calls=2, risk_level="R2",
                timeout_seconds=45.0,
            ),
            WorkflowRecipe(
                recipe_id="file_process",
                name="File Processing",
                intent="document.process",
                description="Read, convert, or analyze document files.",
                capability_sequence=["file_processor"],
                completion_conditions={"requires_evidence": ["file_content"]},
                max_steps=2, max_tool_calls=1, risk_level="R1",
                timeout_seconds=90.0,
            ),
            WorkflowRecipe(
                recipe_id="memory_query",
                name="Memory Query",
                intent="memory.query",
                description="Search or update personal memories.",
                capability_sequence=["memory"],
                completion_conditions={"requires_evidence": ["scoped_memory"]},
                max_steps=1, max_tool_calls=1, risk_level="R3",
                timeout_seconds=15.0,
            ),
            WorkflowRecipe(
                recipe_id="casual_chat",
                name="Casual Chat",
                intent="chat.general",
                description="Ordinary conversation without external tools.",
                capability_sequence=[],
                completion_conditions={},
                max_steps=1, max_tool_calls=0, risk_level="R3",
                timeout_seconds=15.0,
            ),
            WorkflowRecipe(
                recipe_id="group_manage",
                name="Group Management",
                intent="group.manage",
                description="Manage group members, settings, or moderation.",
                capability_sequence=["group_manage"],
                completion_conditions={"tool_required": True},
                max_steps=2, max_tool_calls=1, risk_level="R2",
                timeout_seconds=30.0,
            ),
        ]
        for recipe in defaults:
            self.register(recipe)

    def register(self, recipe: WorkflowRecipe) -> None:
        self._recipes[recipe.recipe_id] = recipe

    def match(self, intent: str) -> WorkflowRecipe | None:
        """Find the best recipe for an intent."""
        # Direct match
        if intent in self._recipes:
            return self._recipes[intent]
        # Prefix match
        for rid, recipe in self._recipes.items():
            if recipe.intent == intent:
                return recipe
        return None

    def list_all(self) -> list[WorkflowRecipe]:
        return list(self._recipes.values())
