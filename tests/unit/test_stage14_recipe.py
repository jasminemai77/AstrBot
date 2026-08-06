from astrbot.core.agent.workflow_recipe import RecipeCatalog, WorkflowRecipe


def test_catalog_has_defaults():
    catalog = RecipeCatalog()
    recipes = catalog.list_all()
    assert len(recipes) >= 8
    ids = [r.recipe_id for r in recipes]
    assert "realtime_query" in ids
    assert "casual_chat" in ids
    assert "image_analysis" in ids


def test_match_by_intent():
    catalog = RecipeCatalog()
    recipe = catalog.match("web.search")
    assert recipe is not None
    assert recipe.name == "Web Search"
    assert recipe.max_steps == 3


def test_casual_chat_no_tools():
    catalog = RecipeCatalog()
    recipe = catalog.match("chat.general")
    assert recipe is not None
    assert recipe.max_tool_calls == 0
    assert len(recipe.capability_sequence) == 0


def test_image_analysis_requires_evidence():
    catalog = RecipeCatalog()
    recipe = catalog.match("image.analyze")
    assert recipe is not None
    assert "image" in recipe.completion_conditions.get("requires_evidence", [])


def test_recipe_is_bounded():
    r1 = WorkflowRecipe(recipe_id="r1", completion_conditions={"x": 1})
    assert r1.is_bounded is True
    r2 = WorkflowRecipe(recipe_id="r2")
    assert r2.is_bounded is False


def test_register_and_match_custom():
    catalog = RecipeCatalog()
    custom = WorkflowRecipe(
        recipe_id="custom_test", name="Custom", intent="custom.test",
        capability_sequence=["tool_a"], max_steps=5,
    )
    catalog.register(custom)
    found = catalog.match("custom.test")
    assert found is not None
    assert found.max_steps == 5


def test_match_unknown_returns_none():
    catalog = RecipeCatalog()
    assert catalog.match("nonexistent.intent") is None
