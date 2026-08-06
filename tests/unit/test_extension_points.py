import pytest

from astrbot.core.star.extension_points import (
    ExtensionPointRegistrationError,
    ExtensionPointRegistry,
    ExtensionPointStaleImplementationError,
)


async def _callback(value):
    return value


@pytest.mark.asyncio
async def test_extension_point_uses_stable_highest_priority() -> None:
    registry = ExtensionPointRegistry()
    await registry.register(
        "presentation.reply_renderer",
        _callback,
        source_plugin_id="plugin/low",
        priority=1,
    )
    high = await registry.register(
        "presentation.reply_renderer",
        _callback,
        source_plugin_id="plugin/high",
        priority=9,
    )

    result, implementation = await registry.invoke("presentation.reply_renderer", "ok")

    assert result == "ok"
    assert implementation.handle == high


@pytest.mark.asyncio
async def test_extension_point_rejects_duplicate_and_cleans_up_plugin() -> None:
    registry = ExtensionPointRegistry()
    handle = await registry.register(
        "presentation.reply_renderer", _callback, source_plugin_id="plugin/reply-card"
    )

    with pytest.raises(ExtensionPointRegistrationError):
        await registry.register(
            "presentation.reply_renderer",
            _callback,
            source_plugin_id="plugin/reply-card",
        )

    assert await registry.unregister_plugin("plugin/reply-card") == 1
    assert await registry.resolve("presentation.reply_renderer") is None
    assert not await registry.unregister(handle)


@pytest.mark.asyncio
async def test_extension_point_reloads_with_new_target_epoch_only() -> None:
    registry = ExtensionPointRegistry()
    old = await registry.register(
        "presentation.reply_renderer", _callback, source_plugin_id="plugin/reply-card"
    )
    await registry.unregister(old)
    new = await registry.register(
        "presentation.reply_renderer", _callback, source_plugin_id="plugin/reply-card"
    )

    assert new.plugin_epoch > old.plugin_epoch
    assert new.implementation_revision > old.implementation_revision
    assert await registry.resolve("presentation.reply_renderer") is not None


@pytest.mark.asyncio
async def test_extension_point_unrelated_plugin_change_does_not_stale_renderer() -> (
    None
):
    registry = ExtensionPointRegistry()
    renderer = await registry.register(
        "presentation.reply_renderer", _callback, source_plugin_id="plugin/reply-card"
    )
    await registry.register(
        "presentation.reply_renderer", _callback, source_plugin_id="plugin/other"
    )
    await registry.unregister_plugin("plugin/other")

    result, implementation = await registry.invoke("presentation.reply_renderer", "ok")

    assert result == "ok"
    assert implementation.handle == renderer


@pytest.mark.asyncio
async def test_extension_point_stale_target_is_not_invoked(monkeypatch) -> None:
    registry = ExtensionPointRegistry()
    await registry.register(
        "presentation.reply_renderer", _callback, source_plugin_id="plugin/reply-card"
    )
    resolved = await registry.resolve("presentation.reply_renderer")
    assert resolved is not None
    await registry.unregister(resolved.handle)

    async def _resolve_stale(_):
        return resolved

    monkeypatch.setattr(registry, "resolve", _resolve_stale)

    with pytest.raises(ExtensionPointStaleImplementationError):
        await registry.invoke("presentation.reply_renderer", "nope")
