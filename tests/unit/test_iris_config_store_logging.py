"""Regression tests for safe IrisMemory configuration initialization logs."""

from __future__ import annotations

import logging
import sys
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace

import pytest

PLUGIN_ROOT = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "plugins"
    / "astrbot_plugin_iris_memory"
)
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

ConfigStore = import_module("iris_memory.config.store").ConfigStore


@pytest.mark.parametrize(
    "config",
    [
        {"general.enabled": True, "general.label": "ordinary-value"},
        {
            "provider.token": "fictional-token-value",
            "provider.api_key": "fictional-key-value",
            "dashboard.password": "fictional-password-value",
            "network.url": "https://private.invalid/query?credential=value",
            "session.cookie": "fictional-cookie-value",
        },
    ],
)
def test_config_store_initialization_logs_only_safe_metadata(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    config: dict[str, object],
) -> None:
    """Config initialization must never serialize the resolved mapping.

    Args:
        monkeypatch: Pytest fixture for replacing the local loader.
        caplog: Pytest fixture for examining captured log records.
        config: Synthetic configuration values including fake sensitive values.
    """
    monkeypatch.setattr(
        "iris_memory.config.store.ConfigLoader",
        lambda *_args, **_kwargs: SimpleNamespace(load=lambda: config),
    )

    with caplog.at_level(logging.INFO, logger="iris_memory.config.store"):
        ConfigStore()

    records = [
        record.getMessage()
        for record in caplog.records
        if "config_store_initialized=true" in record.getMessage()
    ]
    assert len(records) == 1
    record = records[0]
    assert "config_key_count=" in record
    assert "config_section_count=" in record
    assert "config_fingerprint=" in record
    assert "sensitive_value_logged=false" in record
    assert "{" not in record
    for value in config.values():
        assert str(value) not in record
