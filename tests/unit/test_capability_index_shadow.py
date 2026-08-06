from types import SimpleNamespace

import pytest

from astrbot.core.star.capability_index import MinimalCapabilityIndexShadow
from astrbot.core.star.extension_points import ExtensionPointRegistry


async def _renderer(_event):
    return None


@pytest.mark.asyncio
async def test_capability_index_shadow_derives_renderer_and_tool_without_execution() -> (
    None
):
    registry = ExtensionPointRegistry()
    await registry.register(
        "presentation.reply_renderer",
        _renderer,
        source_plugin_id="mai/astrbot_plugin_reply_card",
    )
    tool = SimpleNamespace(
        name="weather_lookup",
        active=True,
        handler_module_path="data.plugins.weather.main",
        owner_plugin_id="mai/weather",
        plugin_instance_generation=3,
        registration_generation=9,
    )
    context = SimpleNamespace(
        get_extension_point_registry=lambda: registry,
        get_llm_tool_manager=lambda: SimpleNamespace(func_list=[tool]),
        get_all_stars=lambda: [
            SimpleNamespace(module_path="data.plugins.weather.main", name="weather")
        ],
    )

    trace = await MinimalCapabilityIndexShadow(context).structured_trace()
    renderer = next(
        record for record in trace["records"] if record.capability_type == "RENDERER"
    )
    llm_tool = next(
        record for record in trace["records"] if record.capability_type == "LLM_TOOL"
    )

    assert trace["derived_only"] is True
    assert renderer.capability_id == "presentation.reply_renderer"
    assert renderer.source_plugin_id == "mai/astrbot_plugin_reply_card"
    assert renderer.plugin_epoch == 1
    assert renderer.capability_revision == 1
    assert llm_tool.capability_name == "weather_lookup"
    assert llm_tool.source_plugin_id == "mai/weather"
