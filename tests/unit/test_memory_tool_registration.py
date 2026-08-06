"""Focused registry tests for explicit Iris memory tools."""

from astrbot.core.provider.func_tool_manager import FunctionToolManager


async def _save_handler(event, content: str) -> str:
    """Provide a minimal save handler for registration tests.

    Args:
        event: Placeholder event accepted by plugin handlers.
        content: Placeholder content accepted by the tool schema.

    Returns:
        A fixed test result.
    """
    return "saved"


async def _other_save_handler(event, content: str) -> str:
    """Provide a distinct handler used to model a name collision.

    Args:
        event: Placeholder event accepted by plugin handlers.
        content: Placeholder content accepted by the tool schema.

    Returns:
        A fixed test result.
    """
    return "other"


async def _search_handler(event, query: str) -> str:
    """Provide a minimal search handler for registration tests.

    Args:
        event: Placeholder event accepted by plugin handlers.
        query: Placeholder query accepted by the tool schema.

    Returns:
        A fixed test result.
    """
    return "found"


def _set_module(handler, module: str) -> None:
    """Set a synthetic plugin module without retaining any user data.

    Args:
        handler: Handler whose import module is modeled.
        module: Safe synthetic plugin module path.
    """
    handler.__module__ = module


def test_memory_tool_registration_is_idempotent_and_exact() -> None:
    """Repeated decorator registration keeps one active exact-name tool."""
    _set_module(_save_handler, "data.plugins.astrbot_plugin_iris_memory.main")
    manager = FunctionToolManager()
    args = [{"name": "content", "type": "string", "description": ""}]

    assert manager.add_func("save_memory", args, "save", _save_handler) == "REGISTERED"
    assert (
        manager.add_func("save_memory", args, "save", _save_handler)
        == "IDEMPOTENT_NOOP"
    )

    summary = manager.memory_tool_registry_summary()
    assert summary["save_memory_active_count"] == 1
    assert summary["memory_tool_name_collision"] is False
    assert len([tool for tool in manager.func_list if tool.name == "save_memory"]) == 1


def test_all_explicit_memory_paths_use_canonical_entrypoint() -> None:
    """The decorator-facing manager method delegates to the canonical entrypoint."""
    _set_module(_save_handler, "data.plugins.astrbot_plugin_iris_memory.main")
    manager = FunctionToolManager()
    tool = manager.spec_to_func(
        "save_memory",
        [{"name": "content", "type": "string", "description": ""}],
        "save",
        _save_handler,
    )

    assert (
        manager.register_tool_canonical(tool, registration_source="TEST") == "REGISTERED"
    )
    assert (
        manager.add_func(
            "save_memory",
            [{"name": "content", "type": "string", "description": ""}],
            "save",
            _save_handler,
        )
        == "IDEMPOTENT_NOOP"
    )


def test_memory_tool_registration_removes_legacy_duplicate_on_rebuild() -> None:
    """A delayed registry rebuild cannot retain two same-identity entries."""
    _set_module(_save_handler, "data.plugins.astrbot_plugin_iris_memory.main")
    manager = FunctionToolManager()
    args = [{"name": "content", "type": "string", "description": ""}]
    manager.add_func("save_memory", args, "save", _save_handler)
    manager.func_list.append(manager.spec_to_func("save_memory", args, "save", _save_handler))

    assert (
        manager.add_func("save_memory", args, "save", _save_handler)
        == "IDEMPOTENT_NOOP"
    )
    assert len([tool for tool in manager.func_list if tool.name == "save_memory"]) == 1


def test_live_canonical_lookup_reconciles_same_identity_duplicates() -> None:
    """Live lookup reconciles duplicate manager entries before exact execution."""
    _set_module(_save_handler, "data.plugins.astrbot_plugin_iris_memory.main")
    manager = FunctionToolManager()
    args = [{"name": "content", "type": "string", "description": ""}]
    manager.add_func("save_memory", args, "save", _save_handler)
    manager.func_list.append(manager.spec_to_func("save_memory", args, "save", _save_handler))

    diagnostics = manager.memory_tool_lookup_diagnostics("save_memory")
    assert diagnostics["active_tool_match_count"] == 2
    assert manager.get_canonical_memory_tool("save_memory") is not None
    assert manager.memory_tool_lookup_diagnostics("save_memory")["active_tool_match_count"] == 1


def test_live_lookup_ignores_permission_wrapped_request_snapshot() -> None:
    """Exact lookup reads the manager collection, not a request ToolSet copy."""
    _set_module(_save_handler, "data.plugins.astrbot_plugin_iris_memory.main")
    manager = FunctionToolManager()
    args = [{"name": "content", "type": "string", "description": ""}]
    manager.add_func("save_memory", args, "save", _save_handler)
    request_snapshot = manager.get_full_tool_set()

    assert len([tool for tool in request_snapshot if tool.name == "save_memory"]) == 1
    assert manager.get_canonical_memory_tool("save_memory") is manager.func_list[0]
    diagnostics = manager.memory_tool_lookup_diagnostics("save_memory")
    assert diagnostics["active_tool_match_count"] == 1
    assert diagnostics["exact_tool_match_count"] == 1


def test_concurrent_memory_registration_keeps_one_active_entry() -> None:
    """Concurrent same-identity registrations commit a single active entry."""
    import concurrent.futures

    _set_module(_save_handler, "data.plugins.astrbot_plugin_iris_memory.main")
    manager = FunctionToolManager()
    args = [{"name": "content", "type": "string", "description": ""}]
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
        results = list(
            executor.map(
                lambda _: manager.add_func("save_memory", args, "save", _save_handler),
                range(20),
            )
        )

    assert results.count("REGISTERED") == 1
    assert manager.memory_tool_registry_summary()["save_memory_active_count"] == 1


def test_memory_tool_registration_keeps_identity_after_handler_binding() -> None:
    """A rebuild deduplicates entries after StarManager wraps their handlers."""
    from functools import partial

    _set_module(_save_handler, "data.plugins.astrbot_plugin_iris_memory.main")
    manager = FunctionToolManager()
    args = [{"name": "content", "type": "string", "description": ""}]
    manager.add_func("save_memory", args, "save", _save_handler)
    registered = manager.func_list[0]
    registered.handler = partial(_save_handler, object())
    legacy_duplicate = manager.spec_to_func("save_memory", args, "save", _save_handler)
    legacy_duplicate.handler_module_path = registered.handler_module_path
    legacy_duplicate.handler = partial(_save_handler, object())
    manager.func_list.append(legacy_duplicate)

    assert (
        manager.add_func("save_memory", args, "save", _save_handler)
        == "IDEMPOTENT_NOOP"
    )
    assert len([tool for tool in manager.func_list if tool.name == "save_memory"]) == 1


def test_memory_tool_name_collision_fails_closed() -> None:
    """A second owner cannot silently replace an explicit-memory tool."""
    _set_module(_save_handler, "data.plugins.astrbot_plugin_iris_memory.main")
    _set_module(_other_save_handler, "data.plugins.other_memory_plugin.main")
    manager = FunctionToolManager()
    args = [{"name": "content", "type": "string", "description": ""}]
    manager.add_func("save_memory", args, "save", _save_handler)

    assert (
        manager.add_func("save_memory", args, "other", _other_save_handler)
        == "NAME_COLLISION"
    )
    summary = manager.memory_tool_registry_summary()
    assert summary["memory_tool_name_collision"] is True
    assert summary["save_memory_active_count"] == 0


def test_search_memory_and_alias_have_only_one_exact_active_match() -> None:
    """Aliases do not create a second exact-name search registration."""
    _set_module(_search_handler, "data.plugins.astrbot_plugin_iris_memory.main")
    manager = FunctionToolManager()
    args = [{"name": "query", "type": "string", "description": ""}]

    manager.add_func("search_memory", args, "search", _search_handler)
    manager.add_func("search_memory_alias", args, "alias", _search_handler)

    exact_matches = [
        tool
        for tool in manager.func_list
        if tool.name == "search_memory" and tool.active
    ]
    summary = manager.memory_tool_registry_summary()
    assert len(exact_matches) == 1
    assert summary["search_memory_active_count"] == 1


def test_plugin_instance_binding_is_shared_by_save_and_search() -> None:
    """The two Iris tools receive one generation for the same plugin instance."""
    _set_module(_save_handler, "data.plugins.astrbot_plugin_iris_memory.main")
    _set_module(_search_handler, "data.plugins.astrbot_plugin_iris_memory.main")
    manager = FunctionToolManager()
    manager.add_func(
        "save_memory",
        [{"name": "content", "type": "string", "description": ""}],
        "save",
        _save_handler,
    )
    manager.add_func(
        "search_memory",
        [{"name": "query", "type": "string", "description": ""}],
        "search",
        _search_handler,
    )

    manager.bind_memory_tools_to_plugin_instance(
        "data.plugins.astrbot_plugin_iris_memory.main",
        "iris/iris_memory",
        object(),
    )
    memory_tools = [
        tool for tool in manager.func_list if tool.name in {"save_memory", "search_memory"}
    ]
    assert {tool.plugin_instance_generation for tool in memory_tools} == {1}
    assert all(tool.registration_plugin_instance_hash for tool in memory_tools)


def test_plugin_reload_replaces_old_memory_tools_before_new_binding() -> None:
    """Reload cleanup leaves one active entry for each exact memory tool name."""
    _set_module(_save_handler, "data.plugins.astrbot_plugin_iris_memory.main")
    _set_module(_search_handler, "data.plugins.astrbot_plugin_iris_memory.main")
    manager = FunctionToolManager()
    manager.add_func(
        "save_memory",
        [{"name": "content", "type": "string", "description": ""}],
        "save",
        _save_handler,
    )
    manager.add_func(
        "search_memory",
        [{"name": "query", "type": "string", "description": ""}],
        "search",
        _search_handler,
    )
    manager.bind_memory_tools_to_plugin_instance(
        "data.plugins.astrbot_plugin_iris_memory.main", "iris/iris_memory", object()
    )
    manager.func_list[:] = [
        tool
        for tool in manager.func_list
        if tool.handler_module_path != "data.plugins.astrbot_plugin_iris_memory.main"
    ]
    manager.add_func(
        "save_memory",
        [{"name": "content", "type": "string", "description": ""}],
        "save",
        _save_handler,
    )
    manager.add_func(
        "search_memory",
        [{"name": "query", "type": "string", "description": ""}],
        "search",
        _search_handler,
    )
    manager.bind_memory_tools_to_plugin_instance(
        "data.plugins.astrbot_plugin_iris_memory.main", "iris/iris_memory", object()
    )

    summary = manager.memory_tool_registry_summary()
    assert summary["save_memory_active_count"] == 1
    assert summary["search_memory_active_count"] == 1
    assert {
        tool.plugin_instance_generation
        for tool in manager.func_list
        if tool.name in {"save_memory", "search_memory"}
    } == {2}
